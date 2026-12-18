"""The OpenQuake workflow: a scenario's keywords, its rupture and its sites authored as one job, reviewed, solved and read.

``prepare`` writes the job.ini from the keywords the template and the run state, builds the rupture from an
earthquake's published products and the site model from a Vs30 raster where the run states them, and stages the run
under its one review. ``solve`` hands it to the box and publishes what the engine exported: each intensity measure's
ground-motion field as a point layer."""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from trid3nt_contracts import new_ulid
from trid3nt_contracts.common import Origin
from trid3nt_contracts.execution import LayerURI

from trid3nt.inputs.run_notes import journal_note
from trid3nt.runtime.bare import BareWorkflow, native_assets, native_files
from trid3nt.runtime.data import Producer
from trid3nt.runtime.fill import ACCEPTED, MISSING, REJECTED, Fill, Verdict, production, read
from trid3nt.runtime.workflow import Deck, RunResult
from trid3nt.inputs.input import Input
from trid3nt.solver.staging import discard_run, new_rundir, stage_run

from .authoring import check_staged_run, serialize
from .errors import OpenquakeError
from .modules import OQ
from .modules.outputs import intensity_measures, points

logger = logging.getLogger("trid3nt.engines.openquake.workflow")

__all__ = ["OpenquakeWorkflow", "publish_outputs"]

#: The dispatch a staged run goes to, by the path it is resolved at CALL time.
_DISPATCH = "trid3nt.engines.openquake.engine.solve_case"

#: What the worker uploads from the run directory: the site table, the mean fields and its verdict.
_OUTPUTS = ["avg_gmf_*.csv", "sitemesh_*.csv", "openquake_metrics.json"]

#: The files of the run directory the engine's exports must leave: the mean field per site.
_RESULTS = ["avg_gmf_*.csv"]
_CLASSICAL_OUTPUTS = ["hazard_map-mean_*.csv", "hazard_curve-mean-*.csv", "openquake_metrics.json"]
_CLASSICAL_NEEDS = ("source_model_logic_tree_file", "gsim_logic_tree_file", "investigation_time",
                    "intensity_measure_types_and_levels", "truncation_level", "maximum_distance", "poes")

#: The keywords a scenario reads that the engine documents with no default. The engine refuses a job without them, so the
#: run refuses before its gate does.
_SCENARIO_NEEDS = ("calculation_mode", "intensity_measure_types", "truncation_level", "maximum_distance",
                   "number_of_ground_motion_fields")

#: How the run states where the earthquake is, one way: the engine's own rupture keywords or the event the products come from.
_RUPTURE_KEYWORDS = ("rupture_dict", "rupture_model_file")

#: How the run states its sites, beside a site model: the engine's own site keywords.
_SITE_KEYWORDS = ("sites", "region")

_JOB = "job.ini"

_ORIGIN, _FINITE, _TENSOR = "usgs.comcat.origin", "usgs.comcat.finite_fault", "usgs.comcat.moment_tensor"
_FETCHES = {"origin_fetch": _ORIGIN, "finite_fault_fetch": _FINITE, "moment_tensor_fetch": _TENSOR}


def _own(workflow: "OpenquakeWorkflow", state: Fill) -> dict[str, Any]:
    """The keywords the run stands on by identifier: the template's, then the run's own over them."""
    own, _ = workflow.floor({name: value for name, value in state.keywords.items() if "/" not in name and name not in _FETCHES})
    return {**{k: v for k, v in workflow.steering.ASSERTED.items() if v is not None}, **own}


async def _fetch(env: Any, row: str, runner: str, **kwargs: Any) -> Any:
    """One fetch the run declares as a data row of its own, produced like any other row (journalled, its layer surfaced)."""
    env.data[row] = Input(Producer(runner=runner, kwargs=kwargs, row=row), name=row)
    return await read(env, row)


def _maximum_distance(extent: Any, origin: Mapping[str, Any]) -> int:
    """The largest hypocentral distance of the extent's corners, in whole kilometres."""
    from pyproj import Geod

    west, south, east, north = getattr(extent, "bbox", extent)
    geod = Geod(ellps="WGS84")
    lon, lat, depth = float(origin["longitude"]), float(origin["latitude"]), float(origin["depth_km"])
    distances = (math.hypot(geod.inv(lon, lat, x, y)[2] / 1000.0, depth)
                 for x in (west, east) for y in (south, north))
    return math.ceil(max(distances))


def _no_product(exc: BaseException) -> bool:
    return str(getattr(exc, "error_code", "")).endswith("_NO_PRODUCT")


class OpenquakeWorkflow(BareWorkflow):
    """OpenQuake: the template's job.ini keywords and the run's, over the one module, solved as a scenario."""

    engine = "openquake"
    solve_step = "solve"

    def input(self, name: str) -> Any:
        declared = next((row for row in self.inputs if row.name == name), None)
        if declared is not None:
            return declared
        if name in _FETCHES:
            return Input(Producer(runner=_FETCHES[name], row=name), name=name)
        return super().input(name)

    def judged(self, state: Fill) -> dict[str, Verdict]:
        refused = super().judged(state)
        own = _own(self, state)
        run = {name: verdict.value for name, verdict in state.inputs.items() if verdict.state == ACCEPTED}
        if own.get("calculation_mode") == "classical":
            for key in _CLASSICAL_NEEDS:
                if not own.get(key):
                    refused[key] = Verdict(MISSING, code="OPENQUAKE_KEYWORD_UNSTATED",
                                           reason=f"State {key}; stage the named model and its referenced files in files." if key.endswith("_file") else f"State {key}.")
            return refused
        needs = [key for key in _SCENARIO_NEEDS if key not in own and key != "maximum_distance"]
        if "gsim" not in own and "gsim_logic_tree_file" not in own:
            needs.append("gsim")
        for key in needs:
            refused[key] = Verdict(MISSING, code="OPENQUAKE_KEYWORD_UNSTATED", reason=f"State {key}.")
        rupture = [key for key in _RUPTURE_KEYWORDS if key in own]
        event = run.get("event_id")
        if len(rupture) + (event is not None) != 1:
            refused["rupture"] = Verdict(
                MISSING if not rupture and event is None else REJECTED, code="OPENQUAKE_RUPTURE_UNSTATED",
                reason="State the rupture one way: rupture_dict (the engine's lon, lat, dep, mag, rake, strike, dip), "
                       "rupture_model_file with its file, or event_id, the ComCat event whose published products build it.")
        return refused

    async def filled(self, wire: Mapping[str, Any], *, model: Mapping[str, str] | None = None,
                     left_open: frozenset[str] = frozenset()) -> Fill:
        state = await super().filled(wire, model=model, left_open=left_open)
        run = production(state).run
        origin = run.get("origin") or run.get("origin_fetch")
        if (_own(self, state).get("calculation_mode") != "classical" and "maximum_distance" not in _own(self, state)
                and not (run.get("extent") is not None and (origin is not None or run.get("event_id") is not None))):
            state.inputs["maximum_distance"] = Verdict(MISSING, code="OPENQUAKE_KEYWORD_UNSTATED",
                                                        reason="State maximum_distance.")
        return state

    @staticmethod
    def _site_refusal(own: Mapping[str, Any], run: Mapping[str, Any]) -> OpenquakeError | None:
        """The refusal of a run that states its sites two ways or none, or states ground with no Vs30; ``None`` where they are stated once."""
        modelled = run.get("vs30") is not None
        sited = [key for key in _SITE_KEYWORDS if key in own]
        if modelled and (sited or "site_model_file" in own):
            return OpenquakeError("State the sites one way: vs30 with extent (a site per cell of ground), or sites or region with "
                                  "reference_vs30_value, or site_model_file with its file.", error_code="OPENQUAKE_SITES_AMBIGUOUS")
        if modelled and run.get("extent") is None:
            return OpenquakeError("State extent: the box whose ground the Vs30 raster makes sites of.", error_code="OPENQUAKE_EXTENT_UNSTATED")
        if not modelled and "site_model_file" not in own:
            if not sited:
                return OpenquakeError("State the sites: vs30 with extent, or sites or region (with region_grid_spacing) with "
                                      "reference_vs30_value, or site_model_file with its file.", error_code="OPENQUAKE_SITES_UNSTATED")
            if "reference_vs30_value" not in own:
                return OpenquakeError("State reference_vs30_value: a site's Vs30 is stated or measured, never defaulted. A Vs30 raster "
                                      "states one per cell.", error_code="OPENQUAKE_VS30_UNSTATED")
        return None

    async def _records(self, env: Any, event: str) -> None:
        """The records of the event the rupture is built from, read into the run by name: its origin, and its finite-fault model
        where USGS inverted one, else its moment tensor. An event with no model is the only case the tensor stands in for."""
        run = env.run
        run["origin"] = await _fetch(env, "origin_fetch", _ORIGIN, event_id=event)
        try:
            run["finite_fault"] = await _fetch(env, "finite_fault_fetch", _FINITE, event_id=event)
        except Exception as exc:  # noqa: BLE001 -- an event USGS never inverted refuses typed, and the tensor stands in
            if not _no_product(exc):
                raise
            run["finite_fault"] = None
            run["moment_tensor"] = await _fetch(env, "moment_tensor_fetch", _TENSOR, event_id=event)

    def _derive(self, name: str, statement: Any, env: Any, state: Fill, work: Path, keywords: dict[str, Any]) -> None:
        """One composite applied over the run: its slots join the keywords, its files are written, and what it says of how it was
        made goes on the run's notes and its inputs as derived."""
        slots, files = OQ.COMPOSITES[name].apply(statement, env.run)
        keywords.update(slots)
        for filename, entry in files.items():
            if "text" in entry:
                (work / filename).write_text(entry["text"], encoding="utf-8")
        facts = next(iter(files.values()))["facts"]
        if name == "Rupture":
            if facts["product"] == "finite_fault":
                journal_note(f"the rupture is the finite-fault model of event {facts['event_id']}: {facts['subfaults']} subfaults at Mw "
                             f"{facts['magnitude_mw']:.2f}, rake {facts['rake']:.0f} degrees (the slip-weighted mean of the subfaults').")
            else:
                journal_note(f"the rupture is the moment tensor {facts['solution']} of event {facts['event_id']} on nodal plane {facts['plane']}: "
                             f"Mw {facts['magnitude_mw']:.2f} from its scalar moment, at the catalogue hypocentre; the engine builds the plane's extent.")
            state.inputs["rupture/event"] = Verdict(ACCEPTED, facts, origin=Origin.DERIVED, source=_FINITE if facts["product"] == "finite_fault" else _TENSOR)
        else:
            journal_note(f"{facts['kept']} sites, one per cell of ground in the Vs30 raster inside the extent; {facts['water_or_ice']} cells of "
                         f"ocean, ice, glacier or lake and {facts['unmeasured']} unmeasured cells are no site.")
            state.inputs["sites/vs30"] = Verdict(ACCEPTED, {"sites": facts["kept"], "extent": facts["extent"]}, origin=Origin.DERIVED,
                                                 source=str(env.sources.get("vs30") or "vs30"))

    async def prepare(self, state: Fill) -> Deck:
        env = production(state)
        run_id = new_ulid()
        work = new_rundir(run_id, stem=self.engine)
        keywords = _own(self, state)
        try:
            if (refusal := self._site_refusal(keywords, env.run)) is not None:
                raise refusal
            files = native_files(env.run.get("files"))
            if files:
                await asyncio.to_thread(native_assets, work, files)
            rupture, sites = keywords.pop("Rupture", None), keywords.pop("Sites", None)
            if env.run.get("event_id") is not None:
                await self._records(env, str(env.run["event_id"]))
                await asyncio.to_thread(self._derive, "Rupture", rupture or {"event_id": "event_id", "plane": "plane", "solution": "solution"},
                                        env, state, work, keywords)
            origin = env.run.get("origin") or env.run.get("origin_fetch")
            if "maximum_distance" not in keywords and env.run.get("extent") is not None and origin is not None:
                distance = _maximum_distance(env.run["extent"], origin)
                keywords["maximum_distance"] = distance
                journal_note(f"maximum_distance is derived as {distance} km: the largest 3D distance from the "
                             "extent's corners to the event hypocentre, rounded up; rupture distance cannot exceed "
                             "distance to the hypocentre.")
                state.inputs["derived/maximum_distance"] = Verdict(ACCEPTED, distance, origin=Origin.DERIVED, source=_ORIGIN)
            if env.run.get("vs30") is not None:
                await asyncio.to_thread(self._derive, "Sites", sites or {"vs30": "vs30", "extent": "extent", "domain": "domain"}, env, state, work, keywords)
            for identifier in keywords:
                OQ.slot(identifier)
            (work / _JOB).write_text(serialize(keywords), encoding="utf-8")
            staged = await stage_run(
                work, run_id, module="openquake", steering=_JOB,
                results=["hazard_map-mean_*.csv"] if keywords.get("calculation_mode") == "classical" else _RESULTS,
                outputs=_CLASSICAL_OUTPUTS if keywords.get("calculation_mode") == "classical" else _OUTPUTS, mesh_inputs=[],
                prefix=self.engine, sheet={}, server_facts={"name": self.name}, result_basename="openquake_metrics.json",
                check=check_staged_run)
            for identifier, value in self.steering.ASSERTED.items():
                if value is not None and identifier in keywords and identifier not in OQ.COMPOSITES:
                    state.inputs.setdefault(f"template/{identifier}", Verdict(ACCEPTED, keywords[identifier], origin=Origin.TEMPLATE,
                                                                              source=self.name))
            return await self.review_native(Deck(state, run_id=run_id, prefix=self.engine, staged=staged))
        except BaseException:
            await asyncio.to_thread(discard_run, run_id, self.engine, stem=self.engine)
            raise

    async def solve(self, deck: Deck) -> RunResult:
        from .engine import solve_case

        result = await self._solve_native(deck, solve_case)
        solved = result.results["solve"]
        published = await publish_outputs(run=solved, name=self.name,
                                          classical=_own(self, deck.state).get("calculation_mode") == "classical")
        if published:
            result.value = published[0]
        return result

    def _inputs(self, run: RunResult, supplied: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        native_rows = {name: verdict for name, verdict in run.inputs.items() if "/" in name}
        inputs = super()._inputs(replace(run, inputs={name: verdict for name, verdict in run.inputs.items()
                                                     if name not in native_rows}), supplied)
        return {**inputs, **{name: {"value": row.value, "origin": row.origin.value, "source": row.source}
                             for name, row in native_rows.items()}}


def _exports(run_id: str, prefix: str) -> list[str]:
    """The keys of the run's exports of one kind, as the worker uploaded them."""
    from trid3nt.store import objects as storage

    listing = storage.client().list_objects_v2(Bucket=storage.runs_bucket(), Prefix=f"{run_id}/{prefix}")
    return sorted(item["Key"] for item in listing.get("Contents", ()))


def _text(key: str) -> str:
    from trid3nt.store import objects as storage

    return storage.client().get_object(Bucket=storage.runs_bucket(), Key=key)["Body"].read().decode("utf-8")


async def publish_outputs(*, run: Mapping[str, Any], name: str, classical: bool = False) -> list[LayerURI]:
    """The engine's mean-field export -> one point layer per intensity measure of the job.

    A published layer is written onto the run's own record as it is emitted."""
    from trid3nt.render.formats import Chart, Deliverable, Vector, publish

    run_id = str(run["run_id"])
    keys = await asyncio.to_thread(_exports, run_id, "hazard_map-mean_" if classical else "avg_gmf_")
    if not keys:
        raise OpenquakeError("the run exported no avg_gmf table, so there is no ground-motion field to publish.",
                             error_code="OPENQUAKE_EXPORT_MISSING")
    text = await asyncio.to_thread(_text, keys[0])
    items = []
    if classical:
        from .modules.outputs import hazard_curve, hazard_maps

        for imt, poe, features in hazard_maps(text):
            items.append(Deliverable(product=Vector(features=features, units=features["features"][0]["properties"]["unit"] or None,
                                                     stem=f"hazard-{imt}-{poe}".replace("(", "").replace(")", "")),
                                     caption=f"{imt} hazard at {poe} probability of exceedance", role="primary",
                                     style={"kind": "reference", "geometry": "point"}))
        for key in await asyncio.to_thread(_exports, run_id, "hazard_curve-mean-"):
            imt = key.rsplit("/", 1)[-1].removeprefix("hazard_curve-mean-").rsplit("_", 1)[0]
            curve = await asyncio.to_thread(_text, key)
            items.append(Deliverable(product=Chart(payload=hazard_curve(curve, imt)), caption=f"{imt} hazard curve"))
    for imt in ([] if classical else intensity_measures(text)):
        features = await asyncio.to_thread(points, text, imt)
        unit = features["features"][0]["properties"]["unit"]
        items.append(Deliverable(
            product=Vector(features=features, units=unit or None, stem=f"gmf-{imt}".replace("(", "").replace(")", "")),
            caption=f"mean {imt} ground motion", role="primary",
            style={"kind": "reference", "geometry": "point"}))
    published = await publish(run_id=run_id, engine="openquake", name=name, items=items)
    return list(published.layers)
