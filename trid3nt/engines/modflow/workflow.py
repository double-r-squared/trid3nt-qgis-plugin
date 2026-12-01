"""The MODFLOW workflow: a template over one module's sheet, meshed, reviewed, solved and read.

``launch`` runs one order - the mesh, the sheet written, validated and staged under its
one review, the solve, the outputs. The publish is the runtime's; this hands it what is
the engine's own: how a solved run is opened, the module table of what its output
control saved, and the run's record."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime
from functools import partial
from importlib import import_module
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Callable, Collection, Mapping, Sequence

from trid3nt_contracts import new_ulid
from trid3nt_contracts.common import Origin
from trid3nt_contracts.execution import LayerURI

from trid3nt.inputs.input import Input
from trid3nt.inputs.instant import event_time
from trid3nt.inputs.slots import BED, DOMAIN, MESH
from trid3nt.runtime import DeclarationError, RunResult, Workflow
from trid3nt.runtime.module import (MOMENT, SlotRefused,
                                                     identify_on,
                                                     keyword_floor)
from trid3nt.runtime.primitives import (Primitive, field, publish_reads,
                                                         unanchored)
from trid3nt.runtime.review import _seat_on, fill_sheet
from trid3nt.runtime.sheet import Filled, Keyword, Sheet
from trid3nt.runtime.sheet import fill_coupled, reference_time
from trid3nt.runtime.sheet import run as run_sheet_
from trid3nt.solver.stop import SolveStopped
from trid3nt.runtime.workflow import EVENT_TIME, Deck
from trid3nt.solver.staging import discard_run

from .authoring import DISV_FILE, MFSIM_FILE
from .authoring.observations import observation_files
from .modules import COUPLED_BODIES, wrapper_for
from .modules.outputs import TRACKED, Solved, filerecord, group_stem
from .modules.ugrid import display_file

if TYPE_CHECKING:
    from trid3nt.runtime.fill import Fill

logger = logging.getLogger("trid3nt.engines.modflow.workflow")

__all__ = ["CONCENTRATION_UNITS", "ModflowWorkflow", "fill_sheet", "publish_outputs", "run_bodies",
           "run_sheet", "stage_sheet"]

#: The dispatch a staged run goes to, by the path it is resolved at CALL time.
_DISPATCH = "trid3nt.engines.modflow.engine.solve_case"

#: The metrics file the worker writes, read back off the run prefix.
_METRICS = "modflow_metrics.json"

#: The simulation's own listing, which mf6 writes beside the model's.
_SIM_LISTING = "mfsim.lst"

_FRAME, = BED.states

#: mf6 carries no unit system, so a run carrying a concentration states the unit it is counted in.
CONCENTRATION_UNITS = Input(
    name="concentration_units",
    desc="The unit every concentration this run carries is counted in - the "
         "unit its source and starting concentrations are stated in, such as "
         "mg/L. A measured concentration is converted into it, and a reading "
         "no conversion reaches refuses")

# The kinds the FloPy meshers lay; a supplied mesh of another kind refuses at its row.
_SUPPLIED_MESH = Input(MESH, name="mesh", coercion=MappingProxyType(
    {"kinds": ("unstructured_tri", "voronoi", "quadtree")})).stated()


def _floor(steering: type, keywords: Mapping[str, Any]
           ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The raw keyword floor routed onto this run's bodies -> the carrier's values and each coupled module's, by identifier."""
    names = list(keywords) if isinstance(keywords, Mapping) else []
    return keyword_floor(run_bodies(steering, names), keywords)


def run_bodies(steering: type, names: Sequence[str] = ()) -> list[type]:
    """This run's bodies in SIMULATION ORDER: the carrier, then each module its Transport/Energy states, then each body a qualified name of this run names.
    A qualifier may add only a body the carrier couples (gwt/gwe); an unknown module word is identify_on's to refuse."""
    bodies = [steering, *(wrapper_for(module)
                          for name, module in COUPLED_BODIES.items()
                          if steering.ASSERTED.get(name) is not None)]
    for name in names:
        module = str(name).partition(":")[0].strip().lower()
        if ":" in str(name) and module in COUPLED_BODIES.values() \
                and all(body.MODULE != module for body in bodies):
            bodies.append(wrapper_for(module))
    return bodies


#: Which coupling composite on the carrier states each coupled body, by module word.
_COMPOSITE_FOR = {module: name for name, module in COUPLED_BODIES.items()}


def replay_keywords(keywords: Mapping[str, Any]) -> dict[str, Any]:
    """Express a qualifier-only GWT deck with its explicit exchange statement."""
    held = dict(keywords)
    if "Transport" not in held and any(name.partition(":")[0].strip().lower() == "gwt"
                                        for name in held if ":" in name):
        return {"Transport": {"slots": {}}, **held}
    return held


def transport_refusal(own: Mapping[str, Any], coupled: Mapping[str, Any]) -> str | None:
    if "gwt" in coupled and own.get("Transport") is None:
        names = ", ".join(f"gwt: {name}" for name in sorted(coupled["gwt"]))
        return f"State Transport to attach gwt, or clear {names}."
    return None


def _compose_coupled(sheet: Sheet, stated: Mapping[str, Mapping[str, Any]],
                     held: Mapping[str, Any]) -> Sheet:
    """Run-stated coupled keywords -> the sheet: composed through the carrier's own coupling composite (the slot checks, the stress expansion and the simulation's-own refusals a template statement takes) and merged onto that body's deck - a body this run names and no template stated is created here."""
    for module, slots in stated.items():
        _, named = sheet.body.COMPOSITES[_COMPOSITE_FOR[module]].apply(
            {"slots": slots}, held)
        if any(content["module"] == module for content in sheet.coupled):
            sheet = fill_coupled(sheet, {module: named[module]["slots"]})
        else:
            body = {**named[module], "stated": sorted(named[module]["slots"])}
            files = {**sheet.files, module: body}
            sheet = replace(sheet, files=MappingProxyType(files))
    return sheet


fill_sheet = partial(fill_sheet, engine="modflow", floor=_floor, compose=_compose_coupled)


def _results(sheet: Sheet) -> list[str]:
    """The files every output control of this run names: what the worker must find written."""
    found: list[str] = []
    for source in (sheet.filled, *(body.get("slots") or {}
                                   for body in sheet.coupled)):
        for identifier, row in source.items():
            if identifier.startswith("OC_") and identifier.endswith("_FILERECORD"):
                value = row.value if isinstance(row, Filled) else row
                if (name := filerecord(value)):
                    found.append(name)
    found += [name for name, _label, _kind in observation_files(sheet.filled, sheet.module)]
    for body in sheet.coupled:
        found += [name for name, _label, _kind in observation_files(body.get("slots") or {}, body_name(body))]
    return found


def body_name(body: Mapping[str, Any]) -> str:
    """The name a coupled body's model is called in the simulation: its own, else its module word."""
    return str(body.get("name") or body["module"])


def _listings(sheet: Sheet) -> list[str]:
    """Every model's listing, and the simulation's: what a failed solve prints its stop into."""
    return [str(sheet.filled["NAM_LIST"].value if "NAM_LIST" in sheet.filled
                else f"{sheet.module}.lst")] + [
        str((body.get("slots") or {}).get("NAM_LIST") or f"{body_name(body)}.lst")
        for body in sheet.coupled]


def _validated(rundir: Path) -> None:
    """mf6's own validate over the directory, leaving nothing of its own behind: a
    listing the parse writes is not an input the solve is handed."""
    from .authoring.validate import validate_authored_simulation

    before = set(rundir.iterdir())
    try:
        validate_authored_simulation(rundir)
    finally:
        for left in set(rundir.iterdir()) - before:
            left.unlink()


def _beside(uri: str, dest: Path) -> None:
    from trid3nt.sources.cache import read_object_bytes_s3

    dest.write_bytes(read_object_bytes_s3(uri))


def answering(sheet: Sheet) -> str:
    """The manifest's module word: the body answering the question - a coupled run is its transport.
    The worker names three simulators, so a PRT body, which solves beside the flow model, is not the word."""
    coupling = [body for body in sheet.coupled if "refine" not in body and body["module"] != "prt"]
    return str(coupling[0]["module"]) if coupling else sheet.module


async def stage_sheet(*, sheet: Sheet, run_id: str, mesh: Mapping[str, Any],
                           prefix: str, server_facts: Mapping[str, Any]
                           ) -> dict[str, Any]:
    """A filled sheet written as the simulation directory, validated by mf6 and staged with the directory checked -> the staged run.
    The DISV is the accepted mesh's own artifact for this layering, staged as its input and copied beside the files
    that name it, so mf6 validates the bytes the solve reads and the staged check digests them."""
    from .authoring.mesh_files import modflow_mesh_files
    from .authoring.simulation import serialize
    from .authoring.staged_check import check_staged_run
    from ...solver.staging import new_rundir, stage_run

    rundir = new_rundir(run_id, stem="modflow")
    disv = (await modflow_mesh_files(sheet=sheet, mesh=mesh))["disv"]
    await asyncio.to_thread(serialize, sheet, rundir, mesh)
    if disv is not None:
        await asyncio.to_thread(_beside, disv, rundir / DISV_FILE)
    # The parse is a container round trip, so it runs off the loop.
    await asyncio.to_thread(_validated, rundir)
    results = _results(sheet)
    listings = _listings(sheet)
    module = answering(sheet)
    return await stage_run(
        rundir, run_id, module=module, steering=MFSIM_FILE,
        results=results, outputs=[*results, *listings, _SIM_LISTING, _METRICS],
        mesh_inputs=[{"gs_uri": disv, "dest": DISV_FILE}] if disv is not None else [], prefix=prefix,
        sheet=sheet.state(), server_facts=server_facts,
        result_basename=(results or listings)[0], check=check_staged_run)


async def run_sheet(*, sheet: Sheet, staged: Mapping[str, Any],
                    mesh: Mapping[str, Any], name: str,
                    moment: str | None = None, frame: str | None = None,
                    units: Mapping[str, str] = MappingProxyType({})) -> dict[str, Any]:
    """A staged run handed to the box -> the run handle.
    Its ``reference_time`` is the instant every published time counts from: the stated ``moment``, else the solve's own start, said on the record as defaulted;
    its ``vertical_frame`` is the zero the bed, and so every head, is counted from; ``units`` what the run stated its outputs in."""
    module, _, attribute = _DISPATCH.rpartition(".")
    def shaped(handle: Mapping[str, Any]) -> dict[str, Any]:
        return {**handle, "mesh": mesh, "module": sheet.module, "name": name,
                "reference_time": reference_time(moment, handle),
                "vertical_frame": frame, "published_units": dict(units)}

    try:
        return shaped(await run_sheet_(staged, dispatch=getattr(import_module(module), attribute)))
    except SolveStopped as stop:
        stop.solved = shaped(stop.solved)
        raise


def _table(solved: Callable[[str], Solved], run_module: str, coupled: Sequence[str], *, mapped: bool = True
           ) -> tuple[list[Primitive], Callable[[Sequence[LayerURI], Mapping[Primitive, str]], None]]:
    """EVERY output row every model's output control saved -> one temporal layer per layer, and the account of the rest; ``coupled`` names the other models.
    A row a model did not save is journalled by the keyword that would have saved it, never refused; ``mapped`` is false for a DISU, whose cells no map face holds, and its observations alone are charts."""
    from trid3nt.inputs.run_notes import journal_note

    rows: list[Primitive] = []
    unsaved: list[str] = []
    if not mapped:
        unsaved.append("the run's grid is the DISU its sheet states, which holds no map face to paint a field on")
    for module in (run_module, *coupled):
        read = solved(module)
        for token, row in read.body.MODULE_OUTPUT.items():
            if not mapped or not read.carried(token):
                continue
            refused = read.unsaved(token)
            if refused is not None:
                unsaved.append(f"no layer carries the {row.name}: {refused}")
                continue
            if token in TRACKED:
                kind, how = TRACKED[token]
                tracked = Primitive(kind, module=None if module == run_module else module)
                rows.append(tracked.chart() if how == "chart" else tracked.layer(style=row.style))
                continue
            # The carrier's rows read off the run's own module; a coupled body's carry its name.
            rows += [field(token, t="every", plane=layer,
                           module=None if module == run_module else module)
                     .animate(style=row.style)
                     for layer in range(1, read.nlay + 1)]
        rows += [Primitive("observations", variable=file, module=None if module == run_module else module).chart()
                 for file, _label, _kind in read.observed()]

    def account(layers: Sequence[LayerURI], why: Mapping[Primitive, str]) -> None:
        from trid3nt.inputs.observation import sited

        for line in unsaved:
            journal_note(line)
        for primitive, reason in why.items():
            # A data input's site miss was said at the read, in the reader's own words.
            if sited(primitive.at):
                continue
            if primitive.kind == "observations":
                journal_note(f"no chart carries the observations of {primitive.variable}: {reason}")
                continue
            journal_note(f"no layer carries the {primitive.variable} of layer "
                         f"{primitive.plane}: {reason}")

    return rows, account


def _record(solved: Solved, name: str) -> LayerURI:
    """The run's own record: the layer-1 head group's file, the mesh every published group rides; it binds no group, so it is DRAWN."""
    from trid3nt.store import objects as storage

    from .authoring.mesh_files import unstructured

    if unstructured(solved.sheet):
        return LayerURI(
            layer_id=f"modflow-{solved.run_id}", name=name, layer_type="mesh",
            uri=str(solved.mesh["display_uri"]), style={"kind": "reference"}, bbox=solved.bbox,
            crs_authid=f"EPSG:{solved.utm_epsg}", reference_time=solved.run.get("reference_time"))
    refused = solved.unsaved("HEAD")
    if refused is not None:
        raise refused
    head = solved.body.MODULE_OUTPUT["HEAD"]
    return LayerURI(
        layer_id=f"modflow-{solved.run_id}", name=name, layer_type="mesh",
        uri=(f"s3://{storage.runs_bucket()}/{solved.run_id}/"
             f"{display_file(group_stem(head, 1))}"),
        style={"kind": "reference"}, bbox=solved.bbox,
        crs_authid=f"EPSG:{solved.utm_epsg}",
        reference_time=solved.run.get("reference_time"))


async def publish_outputs(*, run: Mapping[str, Any], sheet: Sheet,
                          outputs: Sequence[Primitive], captions: Mapping[str, str],
                          params: Mapping[str, Any],
                          anchors: Sequence[Mapping[str, Any]] = (), partial: str | None = None) -> LayerURI:
    """Read what the run saved and publish every output row, one temporal layer per layer, the template's reads beside them.
    A solved run is opened over the sheet it solved, which the handle carries only as its record; a coupled body's
    keywords are its own slots, and a refinement's model is read on the grid it was cut to."""
    from .authoring.mesh_files import unstructured
    from .authoring.refinement import refined_grids
    from .authoring.simulation import coupled_sheet

    opened = {**run, "sheet": sheet}
    coupled = {body_name(body): body for body in sheet.coupled}
    grids = refined_grids(sheet, run["mesh"]) if any("refine" in body for body in sheet.coupled) else {}

    def _solved(name: str) -> Solved:
        body = coupled.get(name)
        if body is None:
            return Solved(opened, wrapper_for(name))
        return Solved(opened, wrapper_for(str(body["module"])), filled=coupled_sheet(sheet, body).filled, model=name,
                      grid=grids.get(name))

    return await publish_reads(
        engine="modflow", run=run, outputs=outputs, captions=captions,
        params=params, anchors=anchors, solved=_solved,
        table=lambda solved: _table(solved, str(run["module"]), list(coupled), mapped=not unstructured(sheet)),
        record=_record, partial=partial)


class ModflowWorkflow(Workflow):
    """MODFLOW: the template module, read by its own names.
    A template DECLARES STEERING (a body over one model), INPUTS, the MESH ask, OUTPUTS and CAPTIONS; this builds every stage off them."""

    engine = "modflow"
    solve_step = "solve"
    moment = EVENT_TIME.name

    def __init__(self, *, coerce: Sequence[Any] = (), **declared: Any) -> None:
        super().__init__(coerce=(*coerce, event_time()), **declared)

    @property
    def steering(self) -> type:
        """The STEERING body: the module wrapper and the slots this question asserts."""
        return self.template.STEERING

    def input_schema(self) -> tuple[Any, str] | None:
        """The module input dictionary this template's STEERING drives: where its values read their schema off."""
        if self._states("INTERFACE", None) is not None:
            return None
        from .modules.module import module_input_dir

        return (module_input_dir(), self.template.STEERING.MODULE)

    def seated(self) -> tuple[Input, ...]:
        """What the mesh ask names of the mesher's own inputs, the moment the run
        opens at, what the types of its rows state, the unit a concentration it
        carries is counted in, then the mesh a caller hands in."""
        from trid3nt.mesh import recipe as asks

        recipe = self.template.MESH
        named = set(asks.input_names(recipe)) if recipe is not None else {asks.RESOLUTION.name}
        carries = "Transport" in self.template.STEERING.ASSERTED
        return (tuple(row for row in asks.INPUTS if row.name in named)
                + (EVENT_TIME,) + super().seated()
                + ((CONCENTRATION_UNITS,) if carries else ()) + (_SUPPLIED_MESH,))

    def published_units(self, stated: Mapping[str, Any] = MappingProxyType({})
                        ) -> Mapping[str, str]:
        """A concentration is published in the unit the run states it in; mf6 states no unit of its own."""
        unit = stated.get(CONCENTRATION_UNITS.name)
        return {"CONCENTRATION": str(unit)} if unit else {}

    def input(self, name: str) -> Any:
        """The template's and the engine's own inputs first, then the keyword a name spells on whichever of this run's bodies carries it."""
        declared = next((row for row in self.inputs if row.name == name), None)
        if declared is not None:
            return declared
        body, identifier = identify_on(run_bodies(self.steering, (name,)), name)
        return Keyword(body, identifier, body is self.steering)

    def bodies(self) -> tuple[str, ...]:
        if self._states("INTERFACE", None) is not None:
            return (self.steering.MODULE, *COUPLED_BODIES.values())
        return super().bodies()

    def judged(self, state: Fill) -> dict[str, Any]:
        refused = super().judged(state)
        if self._states("INTERFACE", None) is None:
            return refused
        from trid3nt.runtime.fill import REJECTED, Verdict

        own, coupled = _floor(self.steering, state.keywords)
        if reason := transport_refusal({**self.steering.ASSERTED, **own}, coupled):
            refused["Transport"] = Verdict(REJECTED, reason=reason, code="MODFLOW_COUPLING_REFUSED")
        return refused

    def check(self) -> None:
        """Refuse at import what this template cannot run on: one domain, one bed,
        a mesh ask and a caption for every output it lists."""
        self._slots()
        if self._states("MESH", None) is None and self._states("INTERFACE", None) is None:
            raise DeclarationError(
                f"{self.name} declares no MESH: a MODFLOW run solves the mesh its "
                "template asks for, or one the caller supplies in its place.")
        self._outputs()

    def unnamed(self) -> tuple[str, ...]:
        """Every input the template names as a plain string - in a composite, the
        mesh ask or an output - that no input of this run is called."""
        from trid3nt.mesh.recipe import input_names

        known = {row.name for row in self.inputs}
        recipe = self.template.MESH
        named = [*self.steering.named(), *(input_names(recipe) if recipe is not None else ()),
                 *(value for p in self._states("OUTPUTS", ())
                   for value in (p.at, p.along, p.within))]
        return tuple(dict.fromkeys(name for name in named
                                   if isinstance(name, str) and name not in known))

    def named_rows(self, held: Collection[str] = ()) -> tuple[str, ...]:
        """Every declared row: each is read without the mesh - the domain and bed the
        mesh is built over, and every row a composite of the sheet reads."""
        return tuple(row.name for row in self.inputs
                     if row.is_row and row is not _SUPPLIED_MESH)

    async def prepare(self, state: Fill) -> Deck:
        """The run up to its deck, in order: the mesh, the sheet written, validated and staged under its review.
        Every stage writes into the run's one mapping and reads off it by plain name."""
        from trid3nt.render.emission import begin_substeps, current_emitter
        from trid3nt.mesh.step import build_declared_mesh, keep_mesh
        from trid3nt.runtime.fill import production, read

        env = production(state)
        run = env.run
        slots = self._slots()
        domain = slots[DOMAIN]
        keywords = dict(state.keywords)
        emitter = current_emitter()
        begin_substeps(emitter, 3 + ("mesh" not in run))

        def stage(label: str, fn: Any, /, **kwargs: Any) -> Any:
            return self._stage(run, label, fn, **kwargs)

        # A supplied mesh is already the run's mesh: its row's ingestion wrote the record the build would have.
        if "mesh" not in run:
            if self.template.MESH is None:
                raise DeclarationError("State mesh_recipe or supply a mesh.", error_code="MODFLOW_GRID_UNSTATED")
            await stage("mesh", build_declared_mesh,
                        mesh=await self._recipe(env, self.template.MESH, set()),
                        name=await read(env, domain),
                        fresh=bool(state.carried.get("restart_clean")))
        await keep_mesh(run["mesh"])
        for name in self.named_rows(run):
            await read(env, name)
        if run.get(EVENT_TIME.name):
            # TDIS states its start in UTC, so the run keeps where on the earth it is beside the instant.
            lon, lat = (await read(env, domain)).centroid
            run[MOMENT] = {"at": datetime.fromisoformat(run[EVENT_TIME.name]),
                           "lon": lon, "lat": lat}
        art = run["mesh"].get("artifact")
        if not getattr(art, "utm_epsg", None):
            from .authoring.accepted_mesh import mesh_missing

            raise mesh_missing("the accepted mesh names no projected zone, so "
                               "nothing solved on it can be placed on the map.")
        name = str(getattr(art, "name", None) or "domain")
        declared = {row.name for row in self.inputs if not row.is_row}
        staged: dict[str, Any] = {}
        # One tag for the run: every card edit re-stages into the same directory and prefix.
        run_id = new_ulid()
        prefix = self.engine

        async def write(sheet: Sheet) -> None:
            # A card edit fills the sheet again, so the staged run is the one the last fill wrote.
            staged.clear()
            staged.update(await stage_sheet(
                sheet=sheet, run_id=run_id, mesh=run["mesh"], prefix=prefix,
                server_facts={"name": name, "utm_epsg": int(art.utm_epsg),
                              "mesh_size_m": run["mesh"].get("min_edge_m")}))

        try:
            await stage("sheet", fill_sheet, steering=self.steering,
                        # A module fills keywords from a row by the NAME of its type, so each type's row is held under that name beside its own.
                        produced={**run, **{slot.name: run[held] for slot, held
                                            in slots.items() if held in run}},
                        params={key: run[key] for key in declared},
                        workflow=self.name,
                        title=self._states("REVIEW_TITLE", ""), keywords=keywords,
                        seat=_seat_on(env), write=write,
                        user=[key for key, verdict in env.inputs.items()
                              if verdict.origin is Origin.USER])
        except BaseException:
            # A run that does not reach the box leaves no staged copy behind.
            await asyncio.to_thread(discard_run, run_id, prefix, stem=self.engine)
            raise
        return Deck(state, run_id=run_id, prefix=prefix, staged=staged, held={"name": name})

    async def solve(self, deck: Deck) -> RunResult:
        """The written deck handed to the box, then its outputs read and published."""
        from trid3nt.mesh.step import keep_mesh
        from trid3nt.runtime.fill import anchors_of

        env = deck.state.env
        run = env.run
        name = deck.held["name"]
        declared = {row.name for row in self.inputs if not row.is_row}

        def stage(label: str, fn: Any, /, **kwargs: Any) -> Any:
            return self._stage(run, label, fn, **kwargs)

        async def products(handle: Mapping[str, Any], partial: str | None) -> Any:
            outputs, captions = self._outputs()
            # A primitive's point, line and band name run inputs; each is read here and rejoins its primitive at publish.
            anchors = await anchors_of(env, outputs)
            return await stage(
                "outputs", publish_outputs, run=handle, sheet=run["sheet"],
                outputs=[unanchored(p) for p in outputs], captions=captions,
                anchors=anchors, params={key: run[key] for key in declared}, partial=partial)

        try:
            solved = await stage("solve", run_sheet, sheet=run["sheet"], staged=deck.staged,
                                 mesh=run["mesh"], name=name,
                                 moment=run.get(EVENT_TIME.name),
                                 frame=run.get(_FRAME.name) or _FRAME.default,
                                 units=self.published_units(run))
        except SolveStopped as stop:
            await self.stopped(stop, run, products)
        await keep_mesh(run["mesh"], solved.get("run_id"))
        return RunResult(value=await products(solved, None), results=dict(run))
