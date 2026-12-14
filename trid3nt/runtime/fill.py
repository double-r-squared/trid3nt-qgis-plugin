"""THE FILL: what puts a value into an input, and the one home of it.

Each input answers on arrival - accepted, rejected with its remedies, missing,
or defaulted to the module's own value - and a sourced input is fetched and
ingested before it answers, so its verdict is real. Filling never launches.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import inspect
import logging
import math
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from typing import Any, Callable, Mapping, Sequence

from trid3nt_contracts.common import Origin
from trid3nt_contracts.coverage import CoverageExtent, SourceChoice

from trid3nt.inputs.geometry import METRES_PER_DEGREE
from trid3nt.inputs.instant import NO_MOMENT_WORD, instant_or_none
from trid3nt.render.emission import current_emitter, substep
from trid3nt.render.uri_registry import lookup_uri_for_handle
from trid3nt.runtime.match import (
    AROUND_PLACE_DEG, HELD_NOTHING, UPSTREAM_FAILED, Need, dropped_from, filled, match, ranked_choice, resumed,
    sources_with_coverage, tried_rows)

from .data import Producer, refuse_wrong_shape
from .sheet import Keyword

from trid3nt.inputs.slots import (
    BED, DISCHARGE, DOMAIN, EXTENT, LEVEL, LINE, MESH, RUN, Slot)
from trid3nt.inputs.input import Input
from trid3nt.inputs.chain import Link
from trid3nt.inputs.bound_domain import Domain, bind_domain, current_domain
from trid3nt.inputs.coverage import bind_reports, drain_reports
from .errors import (DeclarativeError, StepFailedError,
                     SuppliedCoverageError, said)
from . import journal
from .journal import slot_choice
from trid3nt.inputs.run_notes import (
    bind_coverage, bind_notes, cut_coverage, drain_coverage, drain_notes, journal_note)
from trid3nt.inputs.user_input import UserInputError, nearest
from trid3nt.settings import bind_run, reset_run, split_keywords
from trid3nt.inputs.temporal import RATE, STATE

logger = logging.getLogger("trid3nt.runtime.fill")

#: Whether an input the run leaves unstated takes its ranked list's top survivor, and the next where that held
#: nothing; a host registers it. With none the fill takes only a source the run names, and an input left unstated
#: refuses naming the ranked candidates.
_RANKED: dict[str, Callable[[SourceChoice], bool]] = {}

#: The code of a sourced input the run left unstated where nothing takes a ranked source for it.
_UNSTATED = "DATA_SOURCE_UNSTATED"

#: How a refusal names the form of a shape-stating input, by the geometry its slot or its need states.
_SHAPE_FORMS = {
    "polygon": "a polygon: a closed ring of [lon, lat] vertices",
    "polyline": "a line: [lon, lat] vertices in order",
    "rectangle": "a box: [west, south, east, north] in lon/lat",
    "point": "a point: [lon, lat]",
}


def register_rank_pick(takes: Callable[[SourceChoice], bool]) -> None:
    """Install what says whether an unstated sourced input takes its ranked list's top survivor; a later one replaces it."""
    _RANKED["takes"] = takes


def _takes(choice: SourceChoice, named: str) -> bool:
    """Is the list's top survivor asked next: the source the run names while it survives, else the registered pick's say."""
    if not choice.picked:
        return False
    if named and choice.picked == named:
        return True
    takes = _RANKED.get("takes")
    return takes is not None and takes(choice)


def _unstated(name: str, named: str = "") -> StepFailedError:
    """The refusal of a sourced input no source was taken for: the ranked candidates ride its verdict's remedies."""
    held = (f"{named} held nothing here, and the fill takes no other source off the ranked list" if named
            else "the run states no value or source for it, and the fill takes none off the ranked list")
    return StepFailedError(
        f"{name}: {held}. State {name} as a value or a layer, or name one of the ranked sources as its source.",
        error_code=_UNSTATED, step=_data_step_label(name))

async def read(env: "_Env", name: str) -> Any:
    """One input of the run's mapping by its plain name: a declared row nothing
    has read yet is produced on its first read, and a name nothing of the run
    is called refuses by name."""
    if name in env.run:
        return env.run[name]
    if name not in env.data:
        raise StepFailedError(
            f"{name!r} names no input of this run: its inputs are "
            f"{sorted(set(env.run) | set(env.data))}.",
            error_code="INPUT_UNNAMED")
    return await _taken(env, env.data[name])


async def given(env: "_Env", value: Any) -> Any:
    """A string names an input of the run and is read; any other value passes through."""
    return await read(env, value) if isinstance(value, str) else value


async def anchors_of(env: "_Env", outputs: Sequence[Any]) -> list[dict[str, Any]]:
    """Each output's at, along and within read off the run, in output order, to rejoin the primitive at publish."""
    return [{"at": await given(env, p.at), "along": await given(env, p.along),
             "within": await given(env, p.within)} for p in outputs]


async def _taken(env: "_Env", row: Input) -> Any:
    """Produce one row into the run's mapping and stamp where it came from:
    the caller's own where one was supplied, else the source or producer that answered."""
    held = env.run[row.name] = await _produce(env, row)
    env.inputs[row.name] = Verdict(
        ACCEPTED, held,
        origin=(None if held is None else Origin.USER if row.name in env.supplied
                else Origin.PRODUCER),
        source=env.sources.get(row.name) or getattr(row.producer, "runner", ""))
    return held


async def _seed(env: "_Env", decl: Input) -> Any:
    """The point a row is asked at, read off the input its ``at`` names."""
    near = decl.coercion.get("near")
    return await read(env, near) if isinstance(near, str) else near


@dataclass
class _Env:
    data: dict[str, Input]
    #: Every input's verdict, by name - the fill's own mapping, stamped here as well by a row first read during the launch.
    inputs: dict[str, "Verdict"] = field(default_factory=dict)
    #: The workflow this fill belongs to - what a gate card names as the asker.
    workflow: str = ""
    #: The source the run NAMES for a slot, by slot name. It picks among the
    #: survivors of that slot's match and never past its filters.
    picks: dict[str, str] = field(default_factory=dict)
    #: The source the match took for a row, by row name.
    sources: dict[str, str] = field(default_factory=dict)
    source_options: dict[str, dict[str, Any]] | None = None
    choices: dict[str, list[SourceRequest]] | None = None
    #: THE RUN'S ONE MAPPING: stated values, fetched rows, what each stage produced
    #: and the keywords so far, by plain name.
    run: dict[str, Any] = field(default_factory=dict)
    #: Artifacts SUPPLIED rather than produced - a layer handle, a file uri, a
    #: gate's answer. What satisfies a producer-less row.
    supplied: dict[str, Any] = field(default_factory=dict)
    #: How long the solve runs, in seconds, off the deck this run writes: the WINDOW a
    #: matched series source must cover, or the run refuses.
    window_s: float | None = None
    #: The name of the input holding the moment the run opens at; "" where the workflow names none.
    moment: str = ""
    #: The UNIT each slot's value is converted to, by type - the unit of the
    #: keyword that type fills, which the transform fixes. No row states one.
    slot_units: Mapping[Slot, str] = field(default_factory=dict)
    #: What the template CALLS each thing it publishes or measures, by published
    #: variable and by DATA row name; a measured row's caption is the noun its refusals
    #: and journal line are written about.
    captions: Mapping[str, str] = field(default_factory=dict)
    #: The unit each PUBLISHED variable is written in, by the name the result carries;
    #: a row that observes one is read in that unit.
    published_units: Mapping[str, str] = field(default_factory=dict)
    #: The engine lays its own ladder of bed surfaces, so the bed slot neither merges nor fills.
    lays_own_bed: bool = False
    #: The CRS the consumer reads an input in, by input name; a source that takes a target CRS is asked in it.
    read_frames: Mapping[str, str] = field(default_factory=dict)
    #: The box a find that states no place is asked in where no domain does: a case-scope find reads the case's area.
    area: Sequence[float] | None = None


def _data_step_label(name: str) -> str:
    return f"data:{name}"


async def _produce(env: _Env, decl: Input) -> Any:
    """Satisfy one declared artifact, ON DEMAND - when a step that reads it runs.

    An artifact nothing reads costs no fetch; a stated-only row nothing hands in is
    the run's own machinery's answer, and carries no verdict here."""
    from .chains import current

    if (chains := current()) is not None and decl.name in chains.slots:
        from trid3nt.inputs.coverage import reported

        link = chains.slots[decl.name]
        bound = link.terminal(decl).bind(decl)
        value = await chains.resolve(env, bound, link)
        try:
            return await _ingested(env, bound, value,
                                   row=_fetcher_row(env.sources.get(decl.name, ""), bound.data_class)
                                   if link.kind == "fetch" else None)
        finally:
            chains.covered(decl.name, reported(decl.name))
    handed_in = env.supplied.get(decl.name)
    if decl.slot is BED and isinstance(handed_in, list):
        raise StepFailedError(f"{decl.name} takes one surface. Lay ordered surfaces with merge_surfaces.",
                              error_code="BED_EXPLICIT_MERGE_REQUIRED")
    if handed_in is not None:
        _validate_supplied(env, decl, handed_in)
        return await _ingested(env, decl, handed_in, stated_by=_handed_row(decl, handed_in))
    if isinstance(decl.default, Link):
        raise StepFailedError(f"Plan the {decl.name} data links through the case model.",
                              error_code="CHAIN_SCRIPT_REQUIRED")
    if decl.stated_only:
        # The user MAY state one; unstated, the run's own machinery answers - the
        # supplied-mesh builder, the mesher's own edge. No verdict, no sentence.
        return None
    producer = decl.producer
    if producer is None and decl.slot is LINE:
        # THE DOMAIN'S PRODUCER measured this beside the polygon it cut - a reach's
        # centerline rides on the artifact it returned. A body whose producer measured
        # none is asked on the canvas next.
        measured = await _domain_companion(env, "centerline")
        if measured is not None:
            return measured
    if producer is None and decl.slot is RUN:
        # A FINISHED RUN NOBODY NAMED is this case's own, of an engine the row takes; several are offered on
        # the review card, none refuses.
        from trid3nt.inputs.run import case_run

        named = await case_run(tuple(decl.coercion.get("engines") or ()), label=decl.name, tool=env.workflow)
        return await _ingested(env, decl, named)
    if producer is None and decl.data_class:
        # A SLOT THAT STATES A NEED: the match reads every fetcher's row
        # and the runtime declares the row it picked, so the pick earns a
        # journal line like any other producer.
        return await _matched(env, decl)
    if producer is None:
        # A producer-less slot: nothing was handed in, and naming a default
        # fetcher for it would be this library inventing the source.
        shape = decl.geometry or getattr(decl.slot, "geometry", "")
        raise StepFailedError(
            f"Input {decl.name!r} is a producer-less slot and nothing satisfied it: "
            + (f"state it in case.py as {_SHAPE_FORMS[shape]}, or as a layer name or a file uri."
               if shape in _SHAPE_FORMS else "supply a layer or a file uri."),
            error_code="DATA_SLOT_UNSATISFIED", step=_data_step_label(decl.name),
        )
    label = _data_step_label(decl.name)
    value = await _produced(env, producer, label)
    return await _ingested(env, decl, value,
                           _fetcher_row(producer.runner, decl.data_class))


async def _matched(env: _Env, decl: Input) -> Any:
    """Fill a slot that states a NEED, through the match.

    Every slot takes the ONE source its class matched, the bed included; what covers
    the rest is a layer the person composes and hands the slot, never this fill's."""
    near = decl.coercion.get("near")
    if decl.slot is DOMAIN and isinstance(near, str) and await _seed(env, decl) is None:
        # The water a domain stands on is found from a point; with none stated it is never guessed.
        raise StepFailedError(
            f"the {decl.name!r} is found from a point on the water, {near!r}, and "
            f"none was stated: state {near} on the water this run is about, or "
            f"draw or supply {decl.name} itself.",
            error_code="DATA_NEED_UNPLACED", step=_data_step_label(decl.name))
    if "takes" not in _RANKED and not _pick(env, decl, decl.data_class):
        if decl.slot is not None and decl.slot.name in {"rain", "conductivity", "water_table", "thickness"}:
            raise StepFailedError(f"{decl.name}: state {decl.slot.desc}.", error_code=_UNSTATED,
                                  step=_data_step_label(decl.name))
        raise _unstated(decl.name)
    await _somewhere_to_ask(env)
    if decl.slot is BED:
        return await _bed_surface(env, decl, lambda laid, **told: _ingested(env, decl, laid, **told))
    if decl.slot is DOMAIN:
        kind = _asked_of(decl, await _seed(env, decl))
        if kind in ("", "flowline"):
            verified = await _kind_of_the_water_under(env, dataclasses.replace(decl, kind=""))
            if kind == "flowline" and (not verified.kind or decl.kind and verified.kind != "flowline"):
                raise StepFailedError(
                    f"{decl.name} needs its stated point inside an NHD StreamRiver area. "
                    "State a point inside mapped river water or supply the domain itself.",
                    error_code="DATA_NEED_UNMATCHED", step=_data_step_label(decl.name))
            decl = verified
    if decl.slot is DOMAIN and _asked_of(decl, await _seed(env, decl)) == "flowline" and _span_km(env, decl) is None:
        await _reach_length_asked(env, decl)
    # The INGESTION rides INSIDE the probe: a source whose rows the slot finds nothing
    # usable in held nothing for this run, so the next survivor takes its turn.
    beside = await _beside(env, decl)
    choice, value = await _probe(
        env, decl, decl.data_class, decl.name,
        read=lambda answer, row: _ingested(env, decl, answer, row, beside))
    if value is None and not decl.empty_allowed:
        sentence = (f"{choice.sentence} State {decl.slot.desc}."
                    if decl.slot is not None and decl.slot.name in {"rain", "conductivity", "water_table", "thickness"} else choice.sentence)
        raise StepFailedError(sentence, error_code="DATA_NEED_UNMATCHED",
                              step=_data_step_label(decl.name))
    return value


async def _beside(env: _Env, decl: Input) -> dict[str, Any]:
    """The rows this SLOT declared beside the one its own class matched.

    Each is produced here, under this slot, through the match; the slot fetches
    nothing itself. Empty for every slot and kind that declares none."""
    from trid3nt.inputs.slots import needs_of

    seed = await _seed(env, decl)
    held: dict[str, Any] = {}
    for name, word, geometry in needs_of(decl.slot, _asked_of(decl, seed)):
        if (handed := await _handed_beside(env, name)) is not None:
            held[name] = handed
            continue
        aside = dataclasses.replace(decl, name=f"{decl.name}_{name}", kind="",
                                    slot=None, observes=word, geometry=geometry)
        _choice, value = await _probe(env, aside, decl.data_class, aside.name,
                                      record_choice=False, parent=decl)
        if value is None:
            raise StepFailedError(
                f"the {decl.name!r} slot needs the {word} at this place beside "
                f"the {_asked_of(decl, seed)} it stands on, and nothing "
                "measured one here.",
                error_code="DATA_NEED_UNMATCHED",
                step=_data_step_label(aside.name))
        held[name] = value
        if name == "banks":
            from .script import current

            if (capture := current()) is not None:
                capture.banks = value
    return held


async def _handed_beside(env: _Env, name: str) -> Any:
    """The layer the run was handed for a row its domain declares beside itself, or ``None``; used as it is, never fetched."""
    if name not in env.data or env.supplied.get(name) is None:
        return None
    value = await read(env, name)
    journal_note(f"{name} is the layer the run was handed: the run's own fetch of it is not made.")
    return value


async def _kind_of_the_water_under(env: _Env, decl: Input) -> Input:
    """A domain whose seed arrived with no kind takes the kind of the mapped water it stands IN.

    A river's own water surface is asked first, then the waterbody, each through the match as the
    banks are; no water there, or water of another kind, leaves the domain matched as it came."""
    from trid3nt.inputs.domain import kind_under
    from trid3nt.inputs.point import lonlat_of

    seed = await _seed(env, decl)
    if lonlat_of(seed) is None:
        return decl
    kind = ""
    for name, observes in (("water", "water surface"), ("waterbody", "waterbody")):
        aside = dataclasses.replace(decl, name=f"{decl.name}_{name}", kind="", slot=None,
                                    observes=observes, geometry="polygon")
        water = await _handed_beside(env, "banks") if name == "water" else None
        if water is None:
            _choice, water = await _probe(env, aside, decl.data_class, aside.name,
                                         record_choice=False, parent=decl)
        kind = "" if water is None else await asyncio.to_thread(kind_under, water, seed)
        if kind:
            break
    if not kind:
        return decl
    from .script import current

    if (capture := current()) is not None:
        capture.seeds[str(decl.coercion["near"])] = kind
    journal_note(f"{decl.name}: the point it is found from stands in a river's own mapped water (NHD "
                 "StreamRiver), so the domain is the reach walked downstream from it." if kind == "flowline" else
                 f"{decl.name}: the point it is found from stands in a lake or reservoir NHD maps (LakePond or "
                 "Reservoir), so the domain is that waterbody.")
    return dataclasses.replace(decl, kind=kind)


async def _reach_length_asked(env: _Env, decl: Input) -> None:
    """A river run whose reach nobody stated asks for it on the review card; AUTO, or a card left unanswered, refuses naming it.

    The network's own walk length is never taken in its place: how far the reach runs is the run's choice."""
    from trid3nt_contracts.common import Origin
    from trid3nt_contracts.payload_warning import ParamSheet, ParamSheetRow

    from trid3nt.inputs.review import GateCard, gate_input_review, resolve_input_gate_mode
    from .workflow import REACH_LENGTH

    controls = (f"the {decl.name} stands on a river, so it is the reach walked downstream from the point it is found "
                f"from and cut square at its two ends: {REACH_LENGTH.name} is how far, in km, and this template "
                "states none")
    refused = (f"{REACH_LENGTH.name} is unstated: {controls}. State {REACH_LENGTH.name} (greater than 0); a longer "
               "reach is a bigger mesh and a longer solve.")
    if resolve_input_gate_mode() == "auto":
        raise StepFailedError(refused, error_code="REACH_LENGTH_UNSTATED", step=_data_step_label(decl.name))

    async def card() -> GateCard:
        row = ParamSheetRow(name=REACH_LENGTH.name, value=None, units="km", desc=controls[:512],
                            note="nothing states it, and it is never assumed")
        return GateCard(lines=[f"{REACH_LENGTH.name} = ? km: {controls}"],
                        param_sheet=ParamSheet(workflow=env.workflow or decl.name, rows=[row],
                                               title="How long is the river reach?"))

    outcome = await gate_input_review(tool_name=env.workflow or decl.name, entries=[], params={}, present=card)
    answered = (outcome.params or {}).get(REACH_LENGTH.name) if outcome.proceed else None
    try:
        km = float(answered)
    except (TypeError, ValueError):
        km = math.nan
    if not km > 0.0:
        raise StepFailedError(refused if outcome.proceed else f"{refused} ({outcome.cancel_reason})",
                              error_code="REACH_LENGTH_UNSTATED", step=_data_step_label(decl.name))
    env.run[REACH_LENGTH.name] = km
    env.inputs[REACH_LENGTH.name] = Verdict(ACCEPTED, km, origin=Origin.USER)
    from .script import current

    if (capture := current()) is not None:
        capture.params[REACH_LENGTH.name] = km
    journal_note(f"{decl.name}: the river reach is {km:g} km, as answered on the review card.")


async def _bed_surface(env: _Env, decl: Input, ingest: Any = None) -> Any:
    """Take the first source that holds an answer for the bed's class."""
    named = env.picks.get(decl.name)
    if named and _fetcher_row(named, decl.data_class) is None:
        raise StepFailedError(f"{named!r} does not serve the {decl.name} search for {decl.data_class}.",
                              error_code="DATA_NEED_UNMATCHED", step=_data_step_label(decl.name))
    choice, top = await _probe(env, decl, decl.data_class, f"{decl.name} {decl.data_class}")
    if top is None:
        raise StepFailedError(choice.sentence, error_code="DATA_NEED_UNMATCHED",
                              step=_data_step_label(decl.name))
    return await ingest(top) if ingest is not None else top


async def _coverage_repairs(env: _Env, decl: Input, short: Any) -> list[Any]:
    from trid3nt.assist.inventory import source_port
    from trid3nt.assist.ports import Port, satisfies
    from trid3nt.assist.selection import operation_settings
    from trid3nt.inputs.coverage import ACCEPT, GRID_REQUIRED, INTERPOLATE, MERGE, CoverageRepair
    from trid3nt.runtime.match import needed
    from .chains import current

    chains = current()
    link = chains.slots[decl.name]
    if short.code == GRID_REQUIRED:
        return [CoverageRepair("grid_soundings", "Grid the measured survey points")]
    repairs = []
    if not env.lays_own_bed:
        search = link.search(decl)
        need = await _need(env, search, search.data_class, search.name, explicit_point=True)
        taken = {row.get("source") for row in chains.rows.values()}
        rows = [(name, row) for name, row in sources_with_coverage()
                if name not in taken and row.data_class == need.data_class
                and satisfies(source_port(name, need.data_class), Port("raster", meaning=frozenset({"elevation"})))]
        supplied = {arg for name, row in rows for arg in needed(name, row, need)}
        match_result, _ = ranked_choice(dataclasses.replace(need, pick=""), rows, supplied=supplied)
        for name in dict.fromkeys(option.fetcher for option in match_result.rows if not option.excluded):
            row = _matched_row(match_result, name)
            gaps = tuple(sorted(needed(name, row, need)))
            repairs.append(CoverageRepair(MERGE, f"Merge {name} into the unmeasured cells", name, gaps,
                                          operation_settings(MERGE)))
    from trid3nt.routines.grid_soundings import grid_soundings
    from trid3nt.routines.interpolate_surface import interpolate_surface

    sounded = any(node.action is grid_soundings for node in chains.addresses if chains.addresses[node].startswith(
        f"{decl.name}.pipe."))
    if short.farthest_px and (not env.lays_own_bed or sounded):
        settings = operation_settings(INTERPOLATE)
        previous = (link.action is interpolate_surface and link.args.get("region") == short.scope.region
                    and all(link.args.get(arg) == value for arg, _, value in settings))
        if not previous:
            repairs.append(CoverageRepair(INTERPOLATE, "Interpolate the unmeasured cells inside the wet cut",
                                          settings=settings))
    repairs.append(CoverageRepair(ACCEPT, f"Acknowledge {short.code} for this bed and wet cut"))
    return repairs


async def _ranked(env: _Env, decl: Input, data_class: str,
                  label: str) -> SourceChoice:
    """What the match RANKS for this slot over one class, nothing produced.

    A named row is matched for the class it serves, so its ask is the one that class states."""
    return match(await _need(env, decl, data_class, label))


async def _chain_context(env: _Env, decl: Input) -> dict[str, Any]:
    dom = current_domain()
    need = await _need(env, decl, decl.data_class, decl.name, explicit_point=True)
    context = dataclasses.asdict(need)
    context.pop("slot")
    if need.water is not None:
        context["water"] = need.water.model_dump(mode="json")
    return {**context, "bbox": list(dom.bbox) if dom and dom.bbox else None,
            "span_km": _span_km(env, decl)}


def _chain_source_version(spec: Any) -> str:
    from trid3nt.sources._router.hooks import resolve_hook
    from trid3nt.sources._router.router import select_executor
    from trid3nt.workspace.link_lock import digest

    hooks = [resolve_hook(name) for name in spec.hooks.model_dump().values()
             if isinstance(name, str) and name] if spec.hooks is not None else []
    sources = [inspect.getsource(fn) for fn in [select_executor(spec), *hooks]]
    return digest({"row": spec.model_dump(mode="json"), "sources": sources})


async def _chain_request(env: _Env, decl: Input, source: str,
                         options: dict[str, Any], old: Mapping[str, Any], *,
                         unchanged: bool, region: Any = None) -> dict[str, Any]:
    same_source = bool(old and old["source"] == source)
    spec = _spec_of(source) if source else None
    keys = ("source", "request", "rank", "count", "choice", "source_version", "members")
    if source and spec is None:
        raise StepFailedError(f"Source {source!r} is unavailable.",
                              error_code="CHAIN_SOURCE_UNAVAILABLE")
    if same_source and unchanged:
        source_version = _chain_source_version(spec)
        if old["source_version"] == source_version:
            return {key: old[key] for key in keys}
    need = await _need(env, decl, decl.data_class, decl.name, explicit_point=True)
    if region is not None:
        need = dataclasses.replace(need, aoi=tuple(region))
    if source:
        candidates = [(source, row) for row in spec.coverage]
    else:
        candidates = sources_with_coverage()
    choice, survivors = ranked_choice(dataclasses.replace(need, pick=source), candidates, supplied=options)
    if not choice.picked:
        sentence = choice.sentence
        if decl.slot is not None and decl.slot.name in {"conductivity", "water_table", "thickness"}:
            sentence += f" State {decl.slot.desc}."
        raise StepFailedError(sentence, error_code="DATA_NEED_UNMATCHED")
    spec = spec or _spec_of(choice.picked)
    from trid3nt.sources._router.router import validate_options

    overrides = {key: value for key, value in options.items() if key not in {"purpose", "visualize"}}
    validate_options(spec, overrides)
    ask = await _ask_for(env, choice, decl, explicit_point=True)
    if region is not None:
        if 'bbox' not in ask:
            raise StepFailedError(f'{source} cannot be asked over the declared region.',
                                  error_code='CHAIN_REGION_INVALID')
        ask['bbox'] = list(region)
    ask.update(overrides)
    ask.pop("purpose", None)
    ask.pop("visualize", None)
    return {"source": choice.picked, "request": ask,
            "rank": old["rank"] if same_source else survivors.index(choice.picked) + 1,
            "count": old["count"] if same_source else len(survivors),
            "choice": old["choice"] if same_source else choice.model_dump(mode="json"),
            "source_version": _chain_source_version(spec),
            "members": {name: spec.fields[name].model_dump(mode="json") for name in ("time", "series")}
            if {"time", "series"} <= set(spec.fields) else {}}


async def _select_source(env: _Env, decl: Input, node: Link, options: Mapping[str, Any]) -> None:
    from trid3nt.assist.selection import Candidate, ExpandLink
    from trid3nt.runtime.match import needed

    need = await _need(env, decl, decl.data_class, decl.name, explicit_point=True)
    candidates = [(name, row) for name, row in sources_with_coverage() if row.data_class == need.data_class]
    supplied = set(options)
    missing = {}
    for name, row in candidates:
        missing.setdefault(name, set()).update(set(needed(name, row, need)) - supplied)
    answerable = supplied.union(*missing.values())
    _, survivors = ranked_choice(dataclasses.replace(need, pick=""), candidates, supplied=answerable)
    entries = [Candidate(name, (_spec_of(name).docstring or name).strip().partition("\n")[0]) for name in survivors]
    winner = node.action.choose(entries)
    from trid3nt.runtime.match import picked_row

    chosen, _ = ranked_choice(dataclasses.replace(need, pick=winner.name),
                              [(name, row) for name, row in candidates if name == winner.name],
                              supplied=answerable)
    gaps = set(needed(winner.name, picked_row(chosen), need)) - supplied
    raise ExpandLink(node, winner, node.action.position(entries, winner), len(entries), tuple(sorted(gaps)))


async def _chain_fetch(env: _Env, decl: Input, source: str, request: Mapping[str, Any]) -> Any:
    from trid3nt.sources._router.router import bind_pin, reset_pin

    if _spec_of(source) is None:
        raise StepFailedError(f"Pinned source {source!r} cannot reproduce the dropped bytes.",
                              error_code="CHAIN_SOURCE_UNAVAILABLE")
    token = bind_pin(None)
    try:
        return await _call_runner(source, dict(request, purpose=decl.name), _data_step_label(decl.name))
    finally:
        reset_pin(token)


def _chain_feedback(env: _Env, decl: Input, stored: Mapping[str, Any]) -> None:
    choice = SourceChoice.model_validate({**stored["choice"], "slot": decl.name})
    slot_choice(choice)
    journal_note(choice.sentence)
    env.sources[decl.name] = stored["source"]
    if env.choices is not None:
        env.choices.setdefault(decl.name, []).append(
            SourceRequest(stored["source"], stored["rank"], stored["count"], stored["request"]))


async def _probe(env: _Env, decl: Input, data_class: str, label: str, *,
                 read: Any = None, record_choice: bool = True,
                 parent: Input | None = None) -> tuple[SourceChoice, Any]:
    """Match a class, then CALL the survivors in rank order -> the first answer.

    A source holding nothing over this domain, or whose server failed upstream, is dropped and the next takes its turn,
    ranked again past the list's SOURCE_LIST_ROWS rows; a source the run names refuses on an upstream failure, and every survivor
    failing raises the first failure.
    ``read`` is the slot's own reading, so an unreadable record drops out like an empty one.
    A survivor the fill may not take refuses the input, naming none of them as taken."""
    named = _pick(env, decl, data_class)
    parent_named = _pick(env, parent, data_class) if parent is not None else ""
    need = await _need(env, decl, data_class, label)
    choice = match(need, sources_with_coverage())
    ranked = ()
    walked: list[Any] = []
    failed: BaseException | None = None
    if record_choice and env.choices is not None:
        ranked = tuple(dict.fromkeys(row.fetcher for row in choice.rows if not row.excluded))
    while _takes(choice, named) or bool(parent_named and choice.picked):
        ask = await _ask_for(env, choice, decl)
        if choice.picked == named and env.source_options is not None:
            ask.update(env.source_options.get(decl.name, {}))
        row = _runtime_row(env, f"{label.replace(' ', '_')}_{choice.picked.replace('.', '_')}", choice.picked, ask)
        try:
            value = await _produce(env, row)
            if read is not None:
                value = await read(value, _matched_row(choice, choice.picked))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - an empty source drops out
            from trid3nt.sources._router.errors import RouterEmptyError

            if (decl.empty_allowed or decl.slot is not None and decl.slot.name in {
                    "conductivity", "water_table", "thickness"}) \
                    and not isinstance(exc, RouterEmptyError) \
                    and not isinstance(exc.__cause__, RouterEmptyError):
                raise
            if _malformed_ask(exc):
                raise
            if getattr(exc, "retryable", False):
                if choice.picked == named:
                    raise
                failed = failed or exc
                logger.info("%s: %s failed upstream (%s); the next ranked source takes its turn",
                            label, choice.picked, exc)
                choice = dropped_from(choice, choice.picked, f"{UPSTREAM_FAILED} ({str(exc)[:120]})", walked)
                choice, ranked = _beyond(need, choice, walked, ranked)
                continue
            logger.info("%s: %s held nothing (%s); the next survivor takes its "
                        "turn", label, choice.picked, exc)
            choice = dropped_from(choice, choice.picked, f"{HELD_NOTHING} ({exc})", walked)
            choice, ranked = _beyond(need, choice, walked, ranked)
            continue
        slot_choice(choice)
        journal_note(choice.sentence)
        env.sources[decl.name] = choice.picked
        if record_choice and env.choices is not None:
            trace = env.choices.setdefault(decl.name, [])
            trace.append(SourceRequest(choice.picked, ranked.index(choice.picked) + 1, len(ranked), dict(ask)))
        return choice, value
    if failed is not None:
        raise failed
    if choice.picked:
        raise _unstated(decl.name, named if named and named != choice.picked else "")
    slot_choice(choice)
    journal_note(choice.sentence)
    return choice, None


def _beyond(need: Any, choice: SourceChoice, walked: list[Any],
            ranked: tuple[str, ...]) -> tuple[SourceChoice, tuple[str, ...]]:
    """The list once every row it carries was tried: ranked again over the sources not yet asked, since a list carries
    SOURCE_LIST_ROWS rows and the match ranks every survivor. The same list where no source is left."""
    if choice.picked:
        return choice, ranked
    asked = {row.fetcher for row in (*walked, *tried_rows(choice))}
    rest = [(name, row) for name, row in sources_with_coverage() if name not in asked]
    again = match(need, rest) if rest else choice
    if not again.picked or again.picked in asked:
        return choice, ranked
    walked.extend(tried_rows(choice))
    return resumed(walked, again), (*ranked, *(row.fetcher for row in again.rows if not row.excluded
                                                and row.fetcher not in ranked))


def _runtime_row(env: _Env, name: str, runner: str,
                 ask: Mapping[str, Any]) -> Input:
    """One producer row the RUNTIME declares, registered so it is produced like a question's own."""
    row = Input(Producer(runner=runner, kwargs=dict(ask), row=name), name=name)
    env.data[name] = row
    return row


def _spec_of(fetcher: str) -> Any:
    from trid3nt.sources._router.registration import get_spec

    return get_spec(fetcher)


def _source_of(row: Any) -> str:
    """The registered source a coverage row belongs to, "" for a row no source states."""
    from trid3nt.sources._router.registration import registered_spec_names

    return next((name for name in sorted(registered_spec_names())
                 if any(stated is row for stated in getattr(_spec_of(name), "coverage", ()))), "")


def _handed_row(decl: Input, handed_in: Any) -> Any:
    """The row of the fetch a handed-in layer came from, for the class a record slot asks; ``None`` otherwise."""
    if decl.slot is None or not decl.slot.record or not isinstance(handed_in, str):
        return None
    from trid3nt.render import uri_registry

    fetcher = uri_registry.producer_of_handle(handed_in)
    return _fetcher_row(fetcher, decl.data_class) if fetcher else None


def _fetcher_row(fetcher: str, data_class: str, kind: str = "") -> Any:
    """The row THIS source states about THIS class, or ``None``.

    Where a source serves one class two ways (a record beside a prediction) the ranked
    ``kind`` picks the row, since each publishes its own columns and units."""
    if not data_class:
        return None
    return next((row for row in getattr(_spec_of(fetcher), "coverage", ())
                 if row.data_class == data_class
                 and (not kind or row.kind == kind)), None)


def _matched_row(choice: SourceChoice, fetcher: str) -> Any:
    """THE ROW the match produced, or ``None`` where it picked nothing.

    Named by the class asked for and the kind ranked, so a slot is told the statement of the row that answered."""
    kind = next((row.kind for row in choice.rows
                 if row.fetcher == fetcher and not row.excluded), "")
    return _fetcher_row(fetcher, choice.data_class, kind) if fetcher else None


def _mesh_m(env: _Env) -> float | None:
    from trid3nt.mesh.recipe import RESOLUTION

    return env.run.get(RESOLUTION.name)


def _span_km(env: _Env, decl: Input) -> float | None:
    """The reach a span-stating row covers: the run's reach_length_km where it states one, else the need's own."""
    from trid3nt.inputs.user_input import UserInputError
    from .workflow import REACH_LENGTH

    stated = env.run.get(REACH_LENGTH.name)
    if stated is None or (decl.span_km is None and decl.slot is not DOMAIN):
        return decl.span_km
    if not float(stated) > 0.0:
        raise UserInputError(
            f"{REACH_LENGTH.name}={stated} km is not a reach: it is the length of the line the domain is cut to, "
            f"so it is greater than 0, and a value past the end of the mapped network refuses. "
            + (f"Omit it for this template's {decl.span_km:g} km." if decl.span_km is not None
               else "This template states none."), code="REACH_LENGTH_INVALID")
    return float(stated)


def _frame(env: _Env) -> str:
    """The vertical frame this run counts elevations from: the one the bed states, for every reader of it."""
    frame, = BED.states
    return str(env.run.get(frame.name) or frame.default)


async def _need(env: _Env, decl: Input, data_class: str,
                label: str, *, explicit_point: bool = False) -> Need:
    """What this slot asks the world for, assembled off the RUN.

    The class is the slot's; the place is the domain's or the row's own point; the
    window is the run's and the frame is the bed's."""
    seed = await _seed(env, decl)
    lon, lat = _place(seed, explicit_point=explicit_point)
    opens = _opens(env, decl)
    dom = current_domain()
    bbox = (_around(await _with_the_upstream_stem(env, decl, dom.bbox), _mesh_m(env))
            if dom is not None and dom.bbox else
            None if lon is None or lat is None else _about(lon, lat, _span_km(env, decl)))
    return Need(slot=label, data_class=data_class, lon=lon, lat=lat,
                aoi=tuple(bbox) if bbox is not None else None,
                geometry=decl.geometry or getattr(decl.slot, "reads", ""),
                opens=str(opens) if opens else None,
                until=_closes(opens, _window(env, decl)), frame=_frame(env),
                mesh_m=_mesh_m(env), pick=_pick(env, decl, data_class),
                of=_asked_of(decl, seed), measured=_measured(env, decl),
                water=_water())


def _asked_of(decl: Input, seed: Any) -> str:
    """WHAT OF ITS CLASS this row asks the world for.

    The domain asks for its own KIND: the template's, else the one the SEED stands on,
    read off the seed because which water a place is is a fact of the place."""
    from trid3nt.inputs.domain import place_kind

    if decl.slot is DOMAIN:
        return decl.kind or place_kind(seed)
    return str(decl.observes or "")


async def _somewhere_to_ask(env: _Env) -> None:
    """Make sure the run has a PLACE before a source is asked for one.

    A domain CUT out of a box has no polygon until the cut runs, so the extent slot fills first."""
    if current_domain() is not None:
        return
    row = next((r for r in env.data.values() if r.slot is EXTENT), None)
    if row is not None:
        await _produce(env, row)


def _water() -> CoverageExtent | None:
    """The domain's own outline, which is the water a gauge has to stand on.

    The polygon where the domain has one, else its box, and the note says WHICH."""
    from trid3nt.inputs.domain import domain_ring

    dom = current_domain()
    if dom is None:
        return None
    if dom.geometry:
        ring = [(float(x), float(y)) for x, y in domain_ring(dom)]
        note = "the domain's own polygon"
    elif dom.bbox:
        west, south, east, north = (float(v) for v in dom.bbox)
        ring = [(west, south), (east, south), (east, north), (west, north)]
        note = "the domain's own box"
    else:
        return None
    if len(ring) < 3:
        return None
    return CoverageExtent(kind="surface", rings=[ring + [ring[0]]], note=note)


def _cut_polygon() -> dict[str, Any] | None:
    """The polygon the domain was CUT with, or ``None`` where it carries none.

    A box is not a cut: a bed restricted to one would leave dry ground unpainted."""
    dom = current_domain()
    return dict(dom.geometry) if dom is not None and dom.geometry else None


def _pick(env: _Env, decl: Input, data_class: str) -> str:
    """The source this RUN names for this slot, "" where it names none.

    A slot reading two classes takes the name on the class the named source serves."""
    named = str(env.picks.get(decl.name) or "")
    if not named:
        return ""
    if not any(getattr(_spec_of(named), "coverage", ())):
        raise StepFailedError(
            f"the run picks {named!r} for the {decl.name!r} slot and it states "
            "no coverage at all: a source the match never weighs cannot be "
            "picked out of its list.", error_code="DATA_NEED_UNMATCHED")
    return named if _fetcher_row(named, data_class) is not None else ""


def _closes(opens: Any, window_s: float | None) -> str | None:
    """When the run's window closes, off the deck's own length."""
    if not opens or window_s is None:
        return None
    started = instant_or_none(opens)
    if started is None:
        return None
    return (started + timedelta(seconds=float(window_s))).isoformat()


def _place(seed: Any, *, explicit_point: bool = False) -> tuple[float | None, float | None]:
    """The point a slot's coverage is tested at: what the row ranks against, else the domain's centre."""
    from trid3nt.inputs.point import lonlat_of

    # THE POINT a row is asked at, in whatever shape the question stated it: a pick, a
    # pair, a drawn feature. A value no place reads out of is no place, not a refusal.
    near = lonlat_of(seed)
    if near is not None:
        return near
    dom = current_domain()
    if explicit_point or dom is None or not dom.bbox:
        return (None, None)
    west, south, east, north = dom.bbox
    return ((west + east) / 2.0, (south + north) / 2.0)


async def _ask_for(env: _Env, choice: SourceChoice,
                   decl: Input, *, explicit_point: bool = False) -> dict[str, Any]:
    """What a matched source is CALLED with, read off its own declared params.

    A box or a seed for the place, two dates for a window; the matched ROW closes the
    ask and maps its generic attributes onto the params this source states them in."""
    dom = current_domain()
    seed = await _seed(env, decl)
    lon, lat = _place(seed, explicit_point=explicit_point)
    opens = _opens(env, decl)
    return _in_frame(env, decl, choice, filled(
        choice, decl.name.replace("_", " "),
        _around(await _with_the_upstream_stem(env, decl, dom.bbox), _mesh_m(env)) if dom is not None and dom.bbox
        else None if lon is None or lat is None else _about(lon, lat, _span_km(env, decl)),
        Need(slot=decl.name, data_class=choice.data_class, lon=lon, lat=lat,
             opens=str(opens) if opens else None,
             until=_closes(opens, _window(env, decl))),
        {"span_km": _span_km(env, decl), "of": _asked_of(decl, seed) or None,
         "measured": _measured(env, decl) or None,
         "seed_point": None if lon is None or lat is None else [lon, lat]}))


def _in_frame(env: _Env, decl: Input, choice: SourceChoice, ask: dict[str, Any]) -> dict[str, Any]:
    """The ask with the CRS the consumer reads this input in, when the picked source takes a target CRS."""
    frame = env.read_frames.get(decl.name)
    if frame and "target_crs" in getattr(_spec_of(choice.picked), "params", {}):
        ask["target_crs"] = frame
    return ask


async def _with_the_upstream_stem(env: _Env, decl: Input, bbox: Sequence[float]) -> Sequence[float]:
    """The box an INFLOW discharge is asked in: on a river run, the domain's joined with the main stem walked upstream.

    The inflow rule admits a gauge above the release on that walk, outside the domain, so the ask holds the walk."""
    from trid3nt.inputs.domain import walked_bbox

    walk = await _stem(env, "UM") if decl.slot is DISCHARGE else None
    if walk is None:
        return bbox
    over = await asyncio.to_thread(walked_bbox, env.run[walk])
    if over is None:
        return bbox
    west, south, east, north = (float(v) for v in bbox)
    return [min(west, over[0]), min(south, over[1]), max(east, over[2]), max(north, over[3])]


async def _searched_in(env: _Env, decl: Input) -> list[float] | None:
    """The box a need is asked in: the bound domain's box with its margin, else the stated point reached the row's span."""
    dom = current_domain()
    if dom is not None and dom.bbox:
        return _around(dom.bbox, _mesh_m(env))
    lon, lat = _place(await _seed(env, decl))
    return None if lon is None or lat is None else _about(lon, lat, _span_km(env, decl))


def _around(bbox: Sequence[float], mesh_m: float | None) -> list[float]:
    """The domain's box with a MARGIN, which is what a slot asks a source for.

    A surface stopping exactly at the edge leaves the edge nodes standing on nothing."""
    west, south, east, north = (float(v) for v in bbox)
    pad = max(3.0 * float(mesh_m or 0.0), 100.0) / METRES_PER_DEGREE
    lon_pad = pad / max(math.cos(math.radians((south + north) / 2.0)), 0.1)
    return [west - lon_pad, south - pad, east + lon_pad, north + pad]


def _about(lon: float, lat: float, span_km: float | None) -> list[float]:
    """The box a search is placed in while the run has no domain: the stated point, reached the row's own span.

    A row stating no span asks the ground the point stands on, the margin a point is read with everywhere."""
    pad = AROUND_PLACE_DEG if span_km is None else float(span_km) * 1000.0 / METRES_PER_DEGREE
    lon_pad = pad / max(math.cos(math.radians(lat)), 0.1)
    return [lon - lon_pad, lat - pad, lon + lon_pad, lat + pad]


async def _domain_companion(env: _Env, named: str) -> Any:
    """One geometry the DOMAIN's producer measured beside its polygon, or ``None``.

    Read on demand, so a question that never needs the companion never asks for the domain."""
    row = next((r for r in env.data.values() if r.slot is DOMAIN), None)
    if row is None:
        return None
    bound = await read(env, row.name)
    return dict(getattr(bound, "companions", None) or {}).get(named)


async def _ingested(env: _Env, decl: Input, value: Any,
                    row: Any = None, beside: Mapping[str, Any] | None = None,
                    stated_by: Any = None) -> Any:
    """A SLOT's value through the one ingestion its type reads; a plain row's value as it came.
    ``row`` is the row the match took; ``stated_by`` the row of the fetch a handed-in layer came from, which says
    how its record reads and is put to no test of whether it is this run's water.

    Runs off the loop: reading a layer's geometry is object-store IO."""
    if decl.slot is None:
        return value
    from trid3nt.inputs.slots import ingest_slot

    coercion = dict(decl.coercion)
    if "near" in coercion:
        coercion["near"] = await _seed(env, decl)
        if coercion["near"] is None and decl.slot.ingestion == "observation":
            # A record's sites rank against the question's own point where the row names none:
            # ranked against nothing, the source's row order picks, a tributary's gauge as soon as the reach's own.
            coercion["near"] = await _question_seed(env)
    if decl.slot.ingestion == "observation" and row is not None:
        off = await _off_the_reach(env, value, inflow=decl.slot is DISCHARGE)
        if off:
            coercion["off"] = off
    coercion.update(_what_the_run_calls_it(
        env, decl, _asked_of(decl, coercion.get("near"))))
    coercion.update(_the_window_it_is_cut_from(decl))
    coercion.update(_what_the_record_reports(env, decl, row if row is not None else stated_by))
    coercion.update(await _on_the_run_s_frame(env, decl, value, coercion))
    # WHAT THE SLOT DECLARED BESIDE the matched row, and how far the question
    # reaches: the ingestion that states a need is the ingestion that reads it.
    coercion.update(dict(beside or {}))
    if beside:
        coercion["span_km"] = _span_km(env, decl)
        # The reach's inflow face stands one mesh edge above the release, so the release is meshed off the rim.
        coercion["above_m"] = _mesh_m(env)
    if decl.slot is BED:
        from trid3nt.inputs.coverage import WET_HOLE
        from .chains import current

        coercion["water"] = _cut_polygon() or {}
        if (chains := current()) is not None and decl.name in chains.slots:
            scope, acknowledgement = chains.coverage_scope(decl.name, coercion["water"],
                                                            coercion.get("frame"))
            if acknowledgement and acknowledgement != {"code": WET_HOLE, "revision": scope.revision}:
                raise StepFailedError(f"{decl.name}: the coverage acknowledgement needs the current wet cut and input.",
                                      error_code="COVERAGE_ACK_STALE")
            coercion.update(coverage_scope=scope, acknowledged=bool(acknowledgement))
    if decl.slot is DOMAIN and row is not None and _asked_of(decl, coercion.get("near")) == "flowline":
        # A spatial search window bounds the river request. A closed waterbody or basin keeps its own boundary.
        searched = await _searched_in(env, decl)
        if searched is not None:
            coercion["window"] = searched
    if decl.slot is MESH:
        # The domain is filled before any other row, so a supplied mesh is held to the ground this run solves over.
        coercion["over"] = getattr(current_domain(), "bbox", None)
    try:
        ingested = await asyncio.to_thread(ingest_slot, decl.slot, value,
                                           label=decl.name, **coercion)
    except UserInputError as exc:
        if decl.slot is BED and getattr(exc, 'remedies', ()) in (('to_datum',), ('to_elevation',)) and 'coverage_scope' in coercion:
            from trid3nt.inputs.coverage import Coverage, CoverageRepair, Shortfall, report

            scope = coercion['coverage_scope']
            operation = exc.remedies[0]
            repair = (CoverageRepair('to_datum', f'Move {decl.name} to {scope.frame}', at=await _question_seed(env))
                      if operation == 'to_datum' else CoverageRepair('to_elevation', f'Convert {decl.name} to elevation'))
            report(Coverage(decl.name, shortfall=Shortfall(exc.error_code, decl.name, 0, 0, 0,
                                                          scope=scope, repairs=(repair,))))
        raise
    finally:
        if decl.slot is BED and "coverage_scope" in coercion:
            from trid3nt.inputs.coverage import report, reported

            held = reported(decl.name)
            if held is not None and (short := held.shortfall) is not None and not short.accepted and not short.repairs:
                repairs = await _coverage_repairs(env, decl, short)
                report(dataclasses.replace(held, shortfall=dataclasses.replace(short, repairs=tuple(repairs))))
    if decl.slot is DOMAIN and ingested is not None:
        # THE DOMAIN a run solves over IS the run's domain from the moment its
        # slot is filled: what a supplied artifact is checked against, and what
        # a later fetch is bounded by. Nothing else has to acquire an AOI first.
        bind_domain(Domain(bbox=tuple(ingested.bbox),
                           geometry=dict(ingested.geometry),
                           label=ingested.name))
    elif decl.slot is RUN and ingested is not None and current_domain() is None and ingested.bbox:
        # A RUN OVER A FINISHED RUN stands where that run was solved: its mesh's box is the place
        # every later row is asked for.
        bind_domain(Domain(bbox=tuple(ingested.bbox), geometry={}, label=f"run {ingested.run_id}"))
    elif decl.slot is EXTENT and ingested is not None and current_domain() is None:
        # A QUESTION WHOSE DOMAIN IS CUT OUT OF A BOX has no polygon until the cut runs,
        # and the cut's own sources have to be asked somewhere: the window the question
        # was asked in is that place until the domain slot supersedes it.
        bind_domain(Domain(bbox=tuple(ingested.bbox), geometry={},
                           label=ingested.name))
    return ingested


async def _off_the_reach(env: _Env, value: Any, *, inflow: bool = False) -> dict[str | None, str]:
    """The sites of a matched record that are NOT this river run's water, each with why; empty off a river run.

    A site is the reach's when it stands inside the domain AND NLDI's NWIS index lists it on a
    flowline of the main stem walked UM and DM from the release, each the run's reach length; a National Water
    Model reach is placed by its own feature_id, which is a COMID; a station of any other network is placed
    by the domain alone. The INFLOW is read off a USGS
    gauge above the release on the UM stem too, standing outside the domain."""
    from shapely.geometry import Point, shape

    from trid3nt.inputs.domain import above_on, flowline_ids
    from trid3nt.inputs.observation import sites
    from trid3nt.inputs.point import lonlat_of

    row = next((r for r in env.data.values() if r.slot is DOMAIN), None)
    dom = current_domain()
    seed = await _river_seed(env)
    if seed is None:
        return {}
    water = shape(dom.geometry)
    span = _span_km(env, row)
    reach = f"the main stem walked {span:g} km up and down from the release" if span is not None \
        else "the main stem walked up and down from the release"
    upstream = f"the main stem walked {span:g} km upstream" if span is not None else "the main stem walked upstream"
    off: dict[str | None, str] = {}
    stem: dict[str, frozenset[int]] = {}
    for site, name, lon, lat, usgs, comid in await asyncio.to_thread(sites, value):
        placed = lon is not None and lat is not None
        inside = placed and water.covers(Point(lon, lat))
        if not inside and not (inflow and placed and site and (usgs or comid)):
            off[site] = "stands outside the run's domain, the water the reach is cut to"
            continue
        if not site:
            off[site] = "states no site id, so no index can list it on a reach"
            continue
        if not (usgs or comid):
            journal_note(f"{name or site} ({site}) stands inside the run's domain and is placed by it alone: "
                         "NLDI indexes no station of its network on NHDPlus.")
            continue
        if not stem:
            for way in ("UM", "DM"):
                stem[way] = await asyncio.to_thread(flowline_ids, env.run[await _stem(env, way)])
        try:
            own = frozenset({comid}) if comid else await _walked(
                env, f"gauge_{usgs}_reach", {"nwis_site": usgs, "direction": "DM", "distance_km": 0.0})
        except StepFailedError as exc:
            # A retryable failure is raised as it came and never lands here.
            off[site] = f"is placed on no NHDPlus reach ({exc.cause or exc})"
            continue
        if inside:
            if not own & (stem["UM"] | stem["DM"]):
                off[site] = (f"stands on NHDPlus reach {', '.join(map(str, sorted(own)))}, which is not on {reach}")
            continue
        # The release's own flowline is on both walks; a gauge on it is the inflow's only above the release. A
        # reach-wide NWM value has no point along the flowline to measure, so its own reach is the release's.
        shared = own & stem["UM"] & stem["DM"]
        above = bool(own & stem["UM"]) and (not shared or comid is not None or await asyncio.to_thread(
            above_on, await read(env, "reach_stem_um"), next(iter(shared)), (lon, lat), lonlat_of(seed)))
        if not above:
            off[site] = f"stands outside the run's domain and not above the release on {upstream}"
            continue
        journal_note(f"{name or site} ({site}) stands outside the run's domain, above the release on {upstream}: "
                     "a candidate for the inflow's discharge only.")
    return off


async def _river_seed(env: _Env) -> Any:
    """The release a RIVER run's main stem is walked from, or ``None`` off a river run."""
    row = next((r for r in env.data.values() if r.slot is DOMAIN), None)
    dom = current_domain()
    if row is None or dom is None or not dom.geometry:
        return None
    seed = await _question_seed(env)
    if seed is None or await _domain_companion(env, "centerline") is None:
        return None
    return seed


async def _stem(env: _Env, way: str) -> str | None:
    """The name the run holds the main stem walked ``way`` (UM or DM) from the release under, or ``None`` off a river run.

    Walked once, the run's reach length each way, and held in the run's mapping as the runtime's own row."""
    from trid3nt.inputs.domain import REACH_FETCH

    seed = await _river_seed(env)
    if seed is None:
        return None
    span = _span_km(env, next(r for r in env.data.values() if r.slot is DOMAIN))
    name = f"reach_stem_{way.lower()}"
    if name not in env.run:
        env.run[name] = await _produce(env, _runtime_row(env, name, REACH_FETCH, {
            "seed_point": list(seed), "direction": way, **({} if span is None else {"distance_km": span})}))
    return name


async def _walked(env: _Env, name: str, ask: Mapping[str, Any]) -> frozenset[int]:
    """The COMIDs one walk of the network answered, as a DATA row the RUNTIME declares.

    Held in the run's mapping and never given a verdict: an accepted input the body does not declare is an engine keyword."""
    from trid3nt.inputs.domain import REACH_FETCH, flowline_ids

    if name not in env.run:
        env.run[name] = await _produce(env, _runtime_row(env, name, REACH_FETCH, ask))
    return await asyncio.to_thread(flowline_ids, env.run[name])


def _the_window_it_is_cut_from(decl: Input) -> dict[str, Any]:
    """The BOX a domain slot cuts a land-water edge against, where the run has one.

    Empty once a polygon is bound: a domain that arrived closed is cut against nothing."""
    if decl.slot is not DOMAIN:
        return {}
    dom = current_domain()
    if dom is None or dom.geometry or not dom.bbox:
        return {}
    return {"extent": tuple(float(v) for v in dom.bbox)}


def _what_the_run_calls_it(env: _Env, decl: Input,
                           observed: str) -> dict[str, Any]:
    """The UNIT this slot converts to and the NOUN the run says it in.

    The unit is the keyword's, fixed by the transform; a row OBSERVING a published
    variable is read in that variable's unit, else in the unit the record was measured in."""
    told: dict[str, Any] = {}
    unit = (_observed_unit(env, decl, observed)
            if observed and decl.slot.record
            else env.slot_units.get(decl.slot))
    if unit:
        told["to_units"] = unit
    caption = env.captions.get(decl.name)
    if caption:
        told["caption"] = str(caption)
    return told


def _observed_unit(env: _Env, decl: Input, observed: str) -> str:
    """The unit the variable this row OBSERVES is published in.

    A name published under no stated unit refuses: pairing a measurement with a
    variable in another unit would call the difference the model's error."""
    unit = str(env.published_units.get(observed) or "")
    if unit:
        return unit
    raise StepFailedError(
        f"Input {decl.name!r} observes {observed!r}, and this run publishes "
        f"no unit under that name (it publishes "
        f"{', '.join(sorted(n for n, u in env.published_units.items() if u)) or 'nothing named'}). "
        "A record read in its own unit against a variable written in another is "
        "a difference nobody measured: name the variable the run publishes, or "
        "state the unit where that variable is declared.",
        error_code="DATA_NEED_UNMATCHED")


def _what_the_record_reports(env: _Env, decl: Input,
                             row: Any) -> dict[str, Any]:
    """What an OBSERVATION slot is told about the record it was handed.

    Every word is THE MATCHED ROW's own statement, never read across the source's other
    rows; a record with no unit column is read in its measured unit. A record stopping early refuses."""
    if not decl.slot.record:
        return {}
    told: dict[str, Any] = {"window_s": _window(env, decl)}
    if row is not None:
        # A SLOT THAT STATED A NEED names no field: which field carries the reading,
        # the window, the moment and the zero is the source's own map.
        told.update(fields=dict(row.fields), producer=_source_of(row))
    # HOW THE RECORD MOVES IN TIME is the source's own class where the row that
    # answered states one, else the slot's role: a flow is a per-time total and a
    # level is read at an instant. No author states it.
    from trid3nt.inputs.series import quantity_class

    told["quantity"] = (quantity_class(row.data_class) if row is not None
                        else RATE if decl.slot is DISCHARGE else STATE)
    told["at"] = _opens(env, decl)
    return told


def _opens(env: _Env, decl: Input) -> Any:
    """The instant a row is read at: the one its ``when`` names, where the run states it, else the run's moment.
    A stated instant that does not parse refuses by its input's name rather than reading the latest."""
    from trid3nt.inputs.instant import instant as stated_instant

    named = decl.coercion.get("when")
    if not named:
        return env.run.get(env.moment)
    if named not in env.run:
        raise StepFailedError(
            f"Input {decl.name!r} is read when {named!r} says, and no input of "
            f"this run is called that: its inputs are {sorted(env.run)}.",
            error_code="INPUT_UNNAMED")
    held = stated_instant(env.run[named], label=named,
                          code="OBSERVATION_INSTANT_INVALID")
    return held if held is not None else env.run.get(env.moment)


def _measured(env: _Env, decl: Input) -> str:
    """What a row's record measures, as the run input its ``measured`` names states it; "" where it names none."""
    named = decl.coercion.get("measured")
    if not named:
        return ""
    if named not in env.run:
        raise StepFailedError(
            f"Input {decl.name!r} measures what {named!r} says, and no input of "
            f"this run is called that: its inputs are {sorted(env.run)}.",
            error_code="INPUT_UNNAMED")
    return str(env.run[named] or "")


def _window(env: _Env, decl: Input) -> float | None:
    """How long a record must span from the instant it is read at: the run's window, or none at a stated instant, which is read and not forced over."""
    named = decl.coercion.get("when")
    return None if named and env.run.get(named) else env.window_s


async def _on_the_run_s_frame(env: _Env, decl: Input, value: Any,
                              told_so_far: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """What an ELEVATION slot is told about the run's own vertical frame.

    The bed checks its frame and a different frame needs an explicit move. A level record is
    bridged for the gauge the reading picks, which states its own datum."""
    if decl.slot not in (BED, LEVEL):
        return {}
    frame = _frame(env)
    if decl.slot is BED:
        return {"frame": frame}
    told = {"to_datum": frame}
    chosen = await _picked_gauge(decl, value, told_so_far or {}) if decl.slot is LEVEL else None
    source, at = chosen if chosen else (value, None)
    measured = await _measured_offset(env, decl.name, source, frame, at=at)
    return told if measured is None else {**told, "offset": measured}


async def _picked_gauge(decl: Input, value: Any, told: Mapping[str, Any]) -> Any:
    """The level reading's own datum and its site's point, to ask the offset row of, or ``None``.

    A record's gauges each state a zero, so the one the reading picks is known only by
    reading; a record whose picked reading states none is left to the record's own datum."""
    from trid3nt.inputs.observation import ObservationError
    from trid3nt.inputs.slots import ingest_slot

    kept = {k: v for k, v in told.items() if k not in ("to_datum", "caption", "label")}
    try:
        found = await asyncio.to_thread(ingest_slot, decl.slot, value,
                                        label=decl.name, **kept)
    except ObservationError:
        return None
    if found is None or not getattr(found, "datum", None) or found.lon is None:
        return None
    return {"vertical_datum": found.datum}, (found.lon, found.lat)


async def _datum_offset_ask(value: Any, frame: str,
                            seed: Any) -> Mapping[str, Any] | None:
    """What the offset row asks for this source, off the loop: a footprint read.

    A case layer handed by its handle or uri is asked as the record its producer stated, which carries its zero."""
    from trid3nt.inputs.vertical_datum import offset_ask
    from trid3nt.render.uri_registry import lookup_layer_for_handle

    held = lookup_layer_for_handle(value) if isinstance(value, str) else None
    return await asyncio.to_thread(partial(offset_ask, held or value, frame, at=seed))


async def _question_seed(env: _Env) -> Any:
    """The point the QUESTION named, off the row that stands the run on a place, or ``None``.

    Another row's own point ranks a reporting site and is not the question's place."""
    from trid3nt.inputs.point import lonlat_of

    row = next((r for r in env.data.values() if r.slot in (DOMAIN, EXTENT)
                and r.coercion.get("near") is not None), None)
    if row is None:
        return None
    return lonlat_of(await _seed(env, row))


async def _measured_offset(env: _Env, owner: str, value: Any, frame: str,
                           at: Any = None, recorded: Any = None) -> Any:
    """The shift onto the run's frame, measured where the owing source has data, as the record the lock holds.

    ``recorded`` is what an earlier fill measured for the same pair at the same point: it stands, and nothing is asked
    again. ``None`` where no shift is owed, which leaves the alignment to refuse. ``owner`` names the input."""
    from trid3nt.inputs.datum_offset import datum_offset
    from trid3nt.inputs.run_notes import journal_note

    ask = await _datum_offset_ask(value, frame, at or await _question_seed(env))
    if ask is None:
        return None
    if isinstance(recorded, Mapping) and (str(recorded.get("from_frame", "")).lower(), str(recorded.get("to_frame", "")).lower(),
                                          [recorded.get("lon"), recorded.get("lat")]) == (
            ask["from_frame"], ask["to_frame"], list(ask["point"])):
        return recorded
    measured = await asyncio.to_thread(datum_offset, ask["point"], ask["from_frame"], ask["to_frame"])
    journal_note(f"{owner}: the vertical offset onto {frame} is {measured.note}.")
    return {"offset_m": measured.metres, "from_frame": measured.from_frame, "to_frame": measured.to_frame,
            "source": measured.source, "uncertainty_m": measured.uncertainty_m,
            "lon": ask["point"][0], "lat": ask["point"][1]}


def _malformed_ask(exc: BaseException) -> bool:
    """Is this the ASK being wrong, or the case's pinned bytes, rather than the source holding nothing?

    A producer's refusal arrives inside the step that called it, so the whole chain is read."""
    from trid3nt.inputs.user_input import EmptyResultError, UserInputError
    from trid3nt.store.objects import DigestMismatchError
    from trid3nt.sources._router.errors import RouterInputError

    seen: set[int] = set()
    found: BaseException | None = exc
    while found is not None and id(found) not in seen:
        if isinstance(found, EmptyResultError):
            return False
        if isinstance(found, (UserInputError, RouterInputError, DigestMismatchError)):
            return True
        seen.add(id(found))
        found = getattr(found, "cause", None) or found.__cause__
    return False


async def _produced(env: _Env, producer: Producer, label: str) -> Any:
    """Call one producer with its stated kwargs -> what it answered."""
    kwargs = dict(producer.kwargs)
    async with substep(current_emitter(), producer.runner.rsplit(".", 1)[-1]):
        return await _call_runner(producer.runner, kwargs, label)


def _validate_supplied(env: _Env, decl: Input, supplied: Any) -> None:
    """Two checks and no third before a supplied artifact is adopted: the slot's declared
    SHAPE against its class, and that a domain is bound or declared; the artifact's own extent is never read."""
    refuse_wrong_shape(decl, supplied)
    if isinstance(supplied, (int, float)) and not isinstance(supplied, bool):
        # A NUMBER is not an artifact: a stated depth or a stated reading has no
        # extent for a coverage check to be about, and it covers the domain by
        # construction - which is why a slot takes one at all.
        return
    dom = current_domain()
    if dom is not None and dom.bbox is not None:
        return
    if any(row.slot in (DOMAIN, RUN) for row in env.data.values()):
        # A workflow that DECLARES a domain or a finished run carries its own place: the slot binds
        # it the moment it is filled, so a row produced before it is adopted for its declared shape.
        return
    raise SuppliedCoverageError(
        f"the artifact supplied for {decl.name!r} cannot be checked against the "
        "modelled domain: no domain is bound. Resolve the AOI before supplying one."
    )



ACCEPTED, REJECTED, MISSING, DEFAULTED = (
    "accepted", "rejected", "missing", "defaulted")

#: Run controls travel beside the physical inputs.
_CARRIED = ("restart_clean", "until_step", "until_time", "time_limit", "initial_state")

#: The code of a row that was not produced because a param it stands on was refused.
_WAITS = "FILL_NOT_READY"


@dataclass(frozen=True)
class SourceRequest:
    """A chosen fetcher, its place among eligible sources, and the options passed to it."""

    source: str
    rank: int
    candidate_count: int
    options: Mapping[str, Any]


@dataclass(frozen=True)
class Verdict:
    """One input's answer on arrival: its state, the value taken and where it
    came from, or the reason it was refused and what would be taken instead."""

    state: str
    value: Any = None
    reason: str = ""
    remedies: tuple[str, ...] = ()
    code: str = ""
    #: Who stated the value, and the source or producer that names it; none on an input that holds no value.
    origin: Origin | None = None
    source: str = ""
    #: What the fill did with the name on its way in: a name stated on the wrong side of ``keywords`` is moved, and says so.
    note: str = ""
    #: The inputs a row waiting on (``FILL_NOT_READY``) stands on.
    blocked_on: tuple[str, ...] = ()


@dataclass
class Fill:
    """The fill's state: every input's verdict, and what a launch reads."""

    workflow: Any
    inputs: dict[str, Verdict] = field(default_factory=dict)
    stated: dict[str, Any] = field(default_factory=dict)
    carried: dict[str, Any] = field(default_factory=dict)
    #: What an accept rule has to say of a run that launches; a refused or failed one never carries it.
    notes: list[str] = field(default_factory=list)
    env: _Env | None = None
    domain: Domain | None = None
    #: What producing an input said, chose and covered, in that order: the fill
    #: runs before the run's own channels open, so the launch restates them.
    said: tuple[list[str], list[Any], list[str]] = field(
        default_factory=lambda: ([], [], []))
    #: The settings the run states in its keywords, by identifier, and the ones the fill has read: the launch binds the first and carries the second onto the journal.
    settings: dict[str, Any] = field(default_factory=dict)
    settings_read: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The SDK model this is a fill of, by ``name`` and ``version``, which the run's record names; none on a call.
    model: Mapping[str, str] | None = None
    #: What each input's data covers, by name, as its ingestion reported it.
    coverage: dict[str, Any] = field(default_factory=dict)
    #: The inputs a plan leaves unanswered because the case states them ``...``: nothing is fetched or matched for them.
    left_open: frozenset[str] = frozenset()

    @property
    def ready(self) -> bool:
        return not any(v.state in (REJECTED, MISSING)
                       for v in self.inputs.values())

    @property
    def keywords(self) -> dict[str, Any]:
        """The engine's own keywords this fill accepted, by the name the caller
        used: every accepted input the workflow's body does not declare."""
        declared = {row.name for row in self.workflow.inputs}
        return {name: verdict.value for name, verdict in self.inputs.items()
                if verdict.state == ACCEPTED and name not in declared}

    def refusal(self) -> tuple[str, str]:
        """``(code, sentence)`` naming every input that keeps this fill from ready, each reason
        said once, the rows waiting on a refused param in one sentence, and every name moved."""
        held = [(n, v) for n, v in self.inputs.items()
                if v.state in (REJECTED, MISSING)]
        code = next((v.code for _n, v in held if v.code and v.code != _WAITS),
                    _WAITS)
        waiting = [n for n, v in held if v.code == _WAITS]
        said = dict.fromkeys(
            v.reason + (f" Remedies: {', '.join(v.remedies)}." if v.remedies
                        else "") for _n, v in held if v.code != _WAITS)
        if waiting:
            said[f"{', '.join(waiting)} {'are' if len(waiting) > 1 else 'is'} "
                 "produced once the refused inputs above are stated again."] = None
        return code, " ".join([*said, *self.moved])

    @property
    def moved(self) -> list[str]:
        """What the fill said of each name it moved across ``keywords``."""
        return [v.note for v in self.inputs.values() if v.note]


async def fill(state: Fill, values: Mapping[str, Any]) -> Fill:
    """Put ``values`` into their inputs -> the fill's state, each input answered.

    A value is a literal, ``{"layer": id}`` or ``{"source": name}``; a sourced or layer
    input is fetched and ingested first. Inputs not named keep their verdicts."""
    wf = state.workflow
    empty = {row.name for row in wf.inputs if row.is_row and row.empty_allowed
             and row.name in values and values[row.name] is None}
    values = {k: v for k, v in dict(values).items() if v is not None or k in empty}
    for name in _CARRIED:
        if name in values:
            state.carried[name] = values.pop(name)
    for name, source in dict(values.pop("picks", None) or {}).items():
        values[str(name)] = {"source": str(source)}
    keywords = values.pop("keywords", None) or {}
    if not isinstance(keywords, Mapping):
        state.inputs["keywords"] = Verdict(
            REJECTED, keywords, code="KEYWORD_REFUSED",
            reason="keywords takes a mapping of the engine's own keyword names "
            f"to values; got {type(keywords).__name__}.")
        keywords = {}
    stated_settings, unsaid, keywords = split_keywords(keywords)
    state.settings.update(stated_settings)
    for name, reason in unsaid.items():
        state.inputs[name] = Verdict(REJECTED, None, reason=reason, code="KEYWORD_REFUSED")
    values.update({str(name): value for name, value in keywords.items()})
    tokens = (bind_notes(), journal.bind_choices(), bind_coverage())
    reading, run_token = journal.bind_settings(), bind_run(state.settings)
    reports = bind_reports()
    try:
        moves: dict[str, str] = {}
        found = _looked_up(state, values, set(keywords), moves)
        declared = {row.name: row for row in wf.inputs}
        state.stated.update({name: values[name] for name in found
                             if name in declared and not declared[name].is_row})
        args, refused = await _coerced(state)
        # A declared input refused inside keywords keeps that verdict.
        refused |= set(keywords) - set(found)
        # Keywords answer first and every value after them, stated or not; a row
        # stands on both, so the stated rows answer next and the named ones last.
        for name, held in found.items():
            if name not in declared:
                await _answer(state, name, held, values[name])
        for row in wf.inputs:
            if not row.is_row and row.name not in refused:
                await _answer(state, row.name, row, args.get(row.name))
        for name in wf.unnamed():
            state.inputs[name] = Verdict(
                REJECTED, name, code="INPUT_UNNAMED",
                reason=f"the template names {name!r} as an input, and no param, "
                "row or output of this run is called that.")
        # What the workflow refuses of the whole run answers before any unstated row is fetched.
        state.inputs.update(wf.judged(state))
        for name in empty:
            production(state).run[name] = None
            state.inputs[name] = Verdict(ACCEPTED, None, origin=Origin.USER)
        sourced = {row.name: row.default for row in wf.inputs
                   if row.is_row and row.default is not None and row.name not in empty}
        sourced.update({name: values[name] for name, held in found.items()
                        if getattr(held, "is_row", False) and name not in empty})
        # Every stated row is registered before any is produced: producing one
        # forces the domain, which must already see the caller's own.
        for name, value in sourced.items():
            _stated(production(state), declared[name], value)
        # EVERY ROW A STAGE READS WITHOUT THE MESH is produced here: a consumer only reads the mapping, so a row that cannot be
        # produced is refused now, by name, and a READY fill is followed by no fetch but a placed mark's.
        # The place answers first: every other row stands on it.
        for name, value in sorted(sourced.items(), key=lambda item: (
                declared[item[0]].slot not in (DOMAIN, EXTENT, RUN))):
            await _answer(state, name, declared[name], value)
        for name in wf.named_rows(production(state).run) if state.ready else ():
            if name not in production(state).run:
                await _answer(state, name, declared[name], None)
        for name, note in moves.items():
            if name in state.inputs:
                state.inputs[name] = dataclasses.replace(state.inputs[name], note=note)
    finally:
        for held, drain, token in zip(state.said, (
                drain_notes, journal.drain_choices,
                drain_coverage), tokens):
            held += drain(token)
        state.settings_read.update(journal.drain_settings(reading))
        reset_run(run_token)
        state.coverage.update(drain_reports(reports))
    return state


def _engine_keyword(wf: Any, name: str) -> Any:
    """The engine keyword ``name`` spells exactly on this run, or ``None``."""
    try:
        return wf.input(name)
    except Exception:  # noqa: BLE001 - a name no body spells is no keyword
        return None


def _run_length_said(wf: Any) -> str:
    """The sentence naming the keyword the template's module spells its run length in, with the value the template states; empty where the module has none."""
    steering = getattr(wf, "steering", None)
    slot = steering.run_length() if steering is not None else None
    if slot is None:
        return ""
    unit = f" ({slot.unit})" if slot.unit else ""
    stated = steering.ASSERTED.get(slot.identifier)
    return (f" The run length is the engine keyword {slot.keyword}{unit}"
            + (f", stated by this template as {stated:g}" if isinstance(stated, (int, float)) else "")
            + f": keywords={{\"{slot.keyword}\": ...}}.")


def _looked_up(state: Fill, values: Mapping[str, Any], keywords: set[str],
               moves: dict[str, str]) -> dict[str, Any]:
    """Every stated name through the workflow's ONE lookup -> the input each names. A declared
    input stated inside ``keywords``, or an engine keyword spelled exactly beside it, is taken on
    its own side and the move is said; any other name is refused here."""
    wf = state.workflow
    known = sorted(row.name for row in wf.inputs)
    found: dict[str, Any] = {}
    unknown: list[str] = []
    for name, value in values.items():
        if name not in keywords:
            if name in known:
                found[name] = wf.input(name)
            elif isinstance(keyword := _engine_keyword(wf, name), Keyword):
                found[name] = keyword
                moves[name] = (
                    f"{name!r} is an engine keyword and was moved inside "
                    "keywords; state it there.")
            else:
                unknown.append(name)
            continue
        if name in known:
            found[name] = wf.input(name)
            moves[name] = (
                f"{name!r} is an input of {wf.name} and was moved out of "
                "keywords; state it by its own name beside keywords.")
            continue
        try:
            found[name] = wf.input(name)
        except Exception as exc:  # noqa: BLE001 - the refusal is the verdict
            if getattr(exc, "retryable", False):
                raise
            state.inputs[name] = Verdict(REJECTED, value, reason=str(exc),
                                         code="KEYWORD_REFUSED")
    for name in unknown:
        # An invented field resembles no input, so only a near spelling is offered; the keywords sentence is said once, on the last.
        state.inputs[name] = Verdict(
            REJECTED, values[name], code="INPUT_UNNAMED",
            reason=f"{name!r} is not an input of {wf.name} "
            f"({nearest(name, known, cutoff=0.6)})."
            + (_run_length_said(wf) if name == unknown[-1] else "")
            + (" An engine keyword is stated by its own name inside keywords."
               if name == unknown[-1] else ""))
    return found


def restate(state: Fill) -> None:
    """Say on the run in progress what producing its inputs said at the fill."""
    notes, choices, covered = state.said
    for text in notes:
        (cut_coverage if text in covered else journal_note)(text)
    for choice in choices:
        slot_choice(choice)


async def _coerced(state: Fill) -> tuple[dict[str, Any], set[str]]:
    """Every stated value through the workflow's coercions -> what each value input answers
    on, and the names a coercion refused: its typed refusal is that input's verdict."""
    args = dict(state.stated)
    refused: set[str] = set()
    for coercion in state.workflow.coercions:
        try:
            coerced = coercion(args)
            if asyncio.iscoroutine(coerced) or hasattr(coerced, "__await__"):
                coerced = await coerced
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the refusal is the verdict
            if getattr(exc, "retryable", False) \
                    or getattr(exc, "error_code", None) is None:
                raise
            name = str(getattr(coercion, "__name__", "")).split(":")[-1]
            refused.add(name)
            state.inputs[name] = Verdict(REJECTED, state.stated.get(name),
                                         reason=str(exc), code=exc.error_code)
            continue
        args.update(coerced or {})
    return args, refused


def _upstream(exc: BaseException) -> bool:
    """Whether the server a source asked failed: a slot that may be empty refuses it, with the source's own code,
    where an empty answer would say the data is absent."""
    from trid3nt.sources._fetch_common import UpstreamAPIError

    return isinstance(exc, UpstreamAPIError)


async def _answer(state: Fill, name: str, held: Any, value: Any) -> None:
    """ONE input answers: its own accept rule takes the stated value or its default, a row is
    fetched or read and ingested first, and the verdict carries where the value came from."""
    if name in state.left_open:
        return
    row = getattr(held, "is_row", False)
    stated = held.default if value is None else value
    if name == getattr(state.workflow, "moment", "") and isinstance(stated, str) and stated.strip().lower() == NO_MOMENT_WORD:
        state.inputs[name] = Verdict(ACCEPTED, None, origin=Origin.USER)
        return
    if row and isinstance(value, str) and value.strip().lower() == NO_MOMENT_WORD:
        # A row stated "none" is a stated absence: nothing is fetched, and the run reads it as nothing measured.
        production(state).run[name] = None
        state.inputs[name] = Verdict(ACCEPTED, None, origin=Origin.USER)
        return
    try:
        if row:
            await _row(state, held, value)
            return
        taken = None if stated is None else held.accept(stated)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - the refusal is the verdict
        if getattr(exc, "retryable", False) and not (row and held.empty_allowed and _upstream(exc)):
            raise
        picked = None
        if row and state.env is not None:
            picked = state.env.picks.pop(name, None)
            state.env.supplied.pop(name, None)
        code = _refusal_code(exc, name)
        state.inputs[name] = Verdict(
            REJECTED, value, code=code,
            reason=str(exc) if value is not None or not row
            else f"{name!r} could not be produced: {exc}",
            remedies=tuple(exc.remedies) if getattr(exc, "remedies", None)
            else await _instead(state.env, held, picked or "") if picked or code == _UNSTATED
            else (f"a value between {held.bounds[0]} and {held.bounds[1]}",)
            if getattr(held, "bounds", None)
            else await _otherwise(held, value) if row and code != _WAITS else (),
            blocked_on=tuple(getattr(exc, "blocked_on", ())))
        return
    note = getattr(held, "note", "")
    if note and note not in state.notes:
        state.notes.append(note)
    if taken is None and held.required:
        from trid3nt.inputs.point import Point, point_prompt

        if getattr(getattr(state.workflow, "template", None), "INTERFACE", None) is not None and held.type is Point:
            state.inputs[name] = Verdict(MISSING, reason=point_prompt(held), code="POINT_REQUIRED")
            return
        state.inputs[name] = Verdict(
            MISSING, reason=f"{name} was not supplied and has no "
            "default: supply it explicitly - it is never invented.",
            code="GATE_REFUSED")
    elif taken is None:
        state.inputs.pop(name, None)
    else:
        state.inputs[name] = Verdict(
            DEFAULTED if value is None else ACCEPTED, taken,
            origin=Origin.TEMPLATE if value is None else Origin.USER)


def production(state: Fill) -> _Env:
    """The state a sourced input is produced under, built once per fill; it reads every value the fill has seated."""
    from .script import current

    wf = state.workflow
    if state.env is None:
        state.env = _Env(
            data={row.name: row for row in wf.inputs if row.is_row},
            inputs=state.inputs,
            workflow=wf.name,
            window_s=wf.run_window_s(state.keywords), moment=wf.moment,
            slot_units=wf.slot_units(), captions=wf.captions,
            lays_own_bed=wf.lays_own_bed, read_frames=wf.read_frames(),
            source_options={} if state.model is not None else None,
            choices={} if state.model is not None or current() is not None else None)
    state.env.run.update({row.name: getattr(state.inputs.get(row.name), "value", None)
                          for row in wf.inputs if not row.is_row})
    # A unit the run states is published under it, so the table is read off the values just seated.
    state.env.published_units = wf.published_units(state.env.run)
    return state.env


def _stated(env: _Env, decl: Input, value: Any) -> None:
    if isinstance(value, Link):
        return
    if decl.slot is BED and isinstance(value, (list, tuple)):
        # AN ORDERED LIST OF SURFACES: each read as it would be alone, a source kept to be fetched.
        env.supplied[decl.name] = [item if isinstance(item, Mapping) and "source" in item
                                   else _handed(item) for item in value]
    elif isinstance(value, Mapping) and "source" in value:
        env.picks[decl.name] = str(value["source"])
        if env.source_options is not None:
            env.source_options[decl.name] = {k: v for k, v in value.items() if k != "source"}
    elif value is not None:
        env.supplied[decl.name] = _handed(value)


def _handed(value: Any) -> Any:
    """One supplied value as the slot reads it."""
    # A mapping that names no layer IS the value: a drawn geometry arrives as one.
    held = (value["layer"] if isinstance(value, Mapping)
            and "layer" in value else value)
    # A case layer named by its handle is read at its uri; any other string is the value as it came.
    return lookup_uri_for_handle(held) or held if isinstance(held, str) else held


def _waiting(message: str, on: Sequence[str]) -> StepFailedError:
    """The refusal of an input that stands on inputs not answered yet, naming them."""
    error = StepFailedError(message, error_code=_WAITS)
    error.blocked_on = tuple(on)
    return error


async def _row(state: Fill, decl: Input, value: Any) -> None:
    """A sourced input: fetched or read, and ingested, BEFORE it answers."""
    refused = [row.name for row in state.workflow.inputs
               if not row.is_row and row.name in state.inputs and state.inputs[row.name].state == REJECTED]
    if refused:
        raise _waiting(f"{decl.name} stands on the run's params, and one of them was refused.", refused)
    env = production(state)
    _stated(env, decl, value)
    if decl.slot not in (DOMAIN, EXTENT):
        await _place_first(state, env, decl)
    await _taken(env, decl)
    state.domain = current_domain()


def _refusal_code(exc: BaseException, name: str) -> str:
    """The code a refused input carries; an error stating none is a fault, logged with its trace."""
    code = getattr(exc, "error_code", None)
    if code is None:
        logger.warning("input %s refused on an untyped error", name,
                       exc_info=exc)
    return code or "INPUT_REFUSED"


async def _place_first(state: Fill, env: _Env, decl: Input) -> None:
    """A sourced input stands on the run's place, so the place is filled first. A place that
    refuses answers as its own input, once, and the row waits on it.

    Producing a row may register runtime rows, so the loop is over the rows as they stood."""
    for row in list(env.data.values()):
        if row.slot is not DOMAIN or row.name in env.run:
            continue
        if row.name in state.left_open:
            raise _waiting(f"{decl.name} stands on the run's {row.name}, which is left open.", (row.name,))
        if getattr(state.inputs.get(row.name), "state", None) != REJECTED:
            try:
                await _taken(env, row)
                continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the refusal is the place's verdict
                if getattr(exc, "retryable", False):
                    raise
                code = _refusal_code(exc, row.name)
                state.inputs[row.name] = Verdict(
                    REJECTED, None, code=code,
                    reason=f"{row.name!r} could not be produced: {exc}",
                    remedies=await (_instead(env, row, "") if code == _UNSTATED else _otherwise(row, None)))
        raise _waiting(f"{decl.name} stands on the run's {row.name}, which was refused.", (row.name,))


async def _otherwise(decl: Input, value: Any) -> tuple[str, ...]:
    """What a refused row takes instead: each Case layer its slot's ingestion takes, and, for a
    row the match can fill, leaving it unstated."""
    from trid3nt.inputs.accept import layers_taking
    from trid3nt.render.uri_registry import case_layers

    held = case_layers()
    taken = await asyncio.to_thread(layers_taking, decl.slot, decl.name, held) \
        if held and decl.slot is not None and decl.slot.ingest is not None else []
    return (*(f"the Case layer {layer_id} ({label})" if label != layer_id
              else f"the Case layer {layer_id}" for layer_id, label in taken),
            *((f"leave {decl.name} unstated and the run matches a source of "
               f"{decl.data_class}",) if decl.data_class and value is not None and "takes" in _RANKED else ()))


async def _instead(env: _Env, decl: Input, picked: str) -> tuple[str, ...]:
    """The sources the match ranks for this input that a refused pick is not."""
    try:
        choice = await _ranked(env, decl, decl.data_class, decl.name)
    except Exception:  # noqa: BLE001 - no ranking is no remedy to name
        return ()
    return tuple(row.fetcher for row in choice.rows
                 if not row.excluded and row.fetcher != picked)


async def _call_runner(runner: str, kwargs: dict[str, Any], label: str) -> Any:
    """Call a named runner inside the typed error family."""
    return await call(_load(runner), kwargs, label)


async def call(fn: Any, kwargs: dict[str, Any], label: str) -> Any:
    """Call a function, sync or async; what it raises untyped arrives typed with
    its cause, and a retryable gate is raised as it came."""
    try:
        out = fn(**kwargs)
        return await out if inspect.isawaitable(out) else out
    except asyncio.CancelledError:
        raise
    except DeclarativeError:
        raise
    except Exception as exc:  # noqa: BLE001 - re-raised typed, cause preserved
        if getattr(exc, "retryable", False):
            raise
        raise StepFailedError(
            f"step {label!r} failed: {said(exc)}",
            error_code=getattr(exc, "error_code", None) or "STEP_FAILED",
            step=label, cause=exc,
        ) from exc


def _imports(module_path: str, attr: str) -> bool:
    try:
        return hasattr(importlib.import_module(module_path), attr)
    except ImportError:
        return False


def _load(runner: str) -> Any:
    """The runner a row names: a REGISTERED TOOL or entry first (a source's dotted name is one), then a dotted import path.

    A name that resolves as BOTH refuses rather than letting lookup order decide."""
    from trid3nt.tools import TOOL_REGISTRY

    from trid3nt.entries import entry_named

    registered = TOOL_REGISTRY.get(runner) or entry_named(runner)
    module_path, _, attr = runner.rpartition(".")
    if registered is not None and module_path and _imports(module_path, attr):
        raise StepFailedError(
            f"runner {runner!r} is a registered tool AND reads as an import path; "
            "rename one of them.", error_code="RUNNER_AMBIGUOUS")
    if registered is not None:
        return registered.fn
    if not module_path:
        raise StepFailedError(
            f"runner {runner!r} is neither a registered tool nor a dotted import "
            "path.", error_code="RUNNER_UNRESOLVED")
    return getattr(importlib.import_module(module_path), attr)
