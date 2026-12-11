"""A bare TELEMAC deck staged through the module's own sheet and solver."""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import replace
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping
from urllib.parse import urlsplit

from trid3nt_contracts import new_ulid
from trid3nt_contracts.common import Origin

from trid3nt.inputs.input import Input, hydrate
from trid3nt.inputs.slots import BED, CLOUD, DISCHARGE, DOMAIN, EXTENT, LEVEL, LINE, OBSERVE, RAIN, SOIL, WAVE, WEATHER
from trid3nt.mesh.recipe import GRADE, MAX_EDGE, RESOLUTION
from trid3nt.mesh.tool import mesh_op, tool

from ...runtime.bare import NATIVE_EPSG, NATIVE_FILES, BareWorkflow, Declared, native_files, native_name
from ...runtime.fill import MISSING, REJECTED, Fill, Verdict, production
from ...runtime.interface import Interface
from ...runtime.module import SlotRefused
from ...runtime.review import fill_sheet
from ...runtime.workflow import EVENT_TIME, Deck, RunResult
from ...solver.staging import discard_run
from .authoring.cas_validate import CasParseError, import_steering
from .errors import TelemacError
from .modules import ART, T2D, T3D, WAC, WRAPPERS
from .modules.coupling import bare_coupling
from .modules.sheet import TelemacSheet, stage
from .workflow import (
    _ALWAYS_READABLE, _DISPATCH as _DISPATCH, _SUPPLIED_MESH, Measured, Placed, TelemacWorkflow,
    publish_outputs, run_sheet,
)

NATIVE_STEERING = Input(type=str, desc="Existing steering file. State its path or staged URI.").stated()
COUPLING = Input(type=list[dict],
                 desc="Coupled bodies. State module and any required process. The steering filename is optional.").stated()


def _channel_mesh(grade: float):
    return tool.build_mesh(
        mesher="om2d",
        kind="unstructured_tri",
        extent="domain",
        resolution_m="mesh_resolution_m",
        ops=[
            mesh_op("distance_sizing_from_line_function", line_file="rivers",
                    rate=grade, max_edge_length="mesh_max_edge_m"),
            mesh_op("set_rim_size"),
            mesh_op("enforce_mesh_gradation", gradation=grade),
            mesh_op("delete_boundary_faces"),
            mesh_op("delete_faces_connected_to_one_face"),
            mesh_op("make_mesh_boundaries_traversable"),
            mesh_op("fix_mesh", delete_unused=True),
            mesh_op("set_bed", source="bed", condition="pit_fill"),
            mesh_op("set_boundary_roles", runs="domain"),
        ],
    )


CHANNEL_MESH = _channel_mesh(0.20)


def _coast_mesh(obstacle: bool):
    ops = ([mesh_op("set_obstacle", geometry="footprint")] if obstacle else []) + [
        mesh_op("feature_sizing_function"),
        mesh_op("set_rim_size"),
        mesh_op("enforce_mesh_gradation", **({"gradation": "mesh_grade"} if obstacle else {})),
        mesh_op("delete_boundary_faces"),
        mesh_op("delete_faces_connected_to_one_face"),
        mesh_op("make_mesh_boundaries_traversable"),
        mesh_op("fix_mesh", delete_unused=True),
        mesh_op("set_bed", source="bed"),
        mesh_op("identify_ocean_boundary_sections", depth_threshold="open_depth_threshold_m"),
    ]
    return tool.build_mesh(mesher="om2d", kind="unstructured_tri", extent="domain",
                           resolution_m="mesh_resolution_m", ops=ops)


COAST_MESH = _coast_mesh(False)
HARBOUR_MESH = _coast_mesh(True)

_MODULES = "trid3nt.engines.telemac.modules"
_WRAPPER = f"{_MODULES}.telemac2d"

#: Where each name a template document may call or assign is imported from.
VOCABULARY: Mapping[str, str] = MappingProxyType({
    **dict.fromkeys(("Atmosphere", "Boundaries", "GreenAmpt", "Oil", "LANDCOVER_MANNING", "Infiltration", "Rating", "Sources", "Storm", "TracerNames"), _WRAPPER),
    **dict.fromkeys(("GAIA", "KHIONE", "WAQTEL", "mass_balance", "series"), _MODULES),
    **dict.fromkeys(("Dig", "Dredging"), f"{_MODULES}.gaia"),
    "green_ampt_parameters": "trid3nt.routines.green_ampt_parameters",
    "condition_dem": "trid3nt.routines.condition_dem",
    "delineate_watershed": "trid3nt.routines.delineate_watershed",
    "profile": "trid3nt.runtime.primitives",
    "reference_line": f"{_MODULES}.outputs",
    "drogues": f"{_MODULES}.outputs",
    "streeter_phelps": f"{_MODULES}.streeter_phelps",
    "CHANNEL_MESH": __name__,
    "COAST_MESH": __name__,
    "HARBOUR_MESH": __name__,
    "IncidentWave": f"{_MODULES}.artemis",
    "Column": f"{_MODULES}.telemac3d",
    "VerticalGrid": f"{_MODULES}.telemac3d",
    "column": _MODULES,
    "spectrum": _MODULES,
    "WAC": _MODULES,
})


def _placements(values: Mapping[str, Any]) -> dict[str, Measured | Placed]:
    """What the run places and measures against its own world, read off the composites stated.

    A point source enters at the ``release`` point, wet in the run it continues; an outlet rating reads the infiltration's land cover and the storm's rain."""
    found: dict[str, Measured | Placed] = {}
    if values.get("incident_wave"):
        found["footprint"] = Measured("footprint", kind="footprint",
            reads={"value": "structure", "width_m": "barrier_width_m"},
            asked={"asked": "the structure this question asks about", "code": "ARTEMIS_STRUCTURE_INVALID"})
        found["settled"] = Measured("settled", kind="harbour",
            reads={"structure": "structure", "structure_width_m": "barrier_width_m",
                   "wave_period_s": "WAVE_PERIOD", "wave_height_m": "wave_height_m",
                   "wave_direction_deg": "DIRECTION_OF_WAVE_PROPAGATION", "reflection_coef": "reflection_coef",
                   "open_depth_threshold_m": "open_depth_threshold_m"},
            asked={"result_basename": values.get("RESULTS_FILE"), "deck": values["_workflow_name"]})
        found["transect"] = Measured("transect", kind="transect",
            reads={"value": "structure", "bearing_deg": "DIRECTION_OF_WAVE_PROPAGATION",
                   "length_m": "transect_length_m"},
            asked={"convention": "trig", "code": "ARTEMIS_STRUCTURE_INVALID"})
    if values.get("sources"):
        point = values["sources"].get("point", "release")
        found["source"] = Placed("source", point=point, label="Outfall" if point == "outfall_coords" else "Release point", continues=True)
    for body in values.get("coupling") or ():
        if dredging := (body.get("slots") or {}).get("dredging"):
            found["dredge"] = _dredge(body["slots"], dredging)
    rating = values.get("rating")
    if rating and rating.get("measured") == "outlet":
        storm, infiltration = values.get("storm") or {}, values.get("infiltration") or values.get("green_ampt") or {}
        found["outlet"] = Measured(
            "outlet", kind="rating",
            reads={"landcover": infiltration.get("landcover"),
                   "rain": storm.get("rain")},
            asked={"roughness": infiltration.get("table"), "unmapped": infiltration.get("unmapped")})
    return found


def _dredge(bed: Mapping[str, Any], dredging: Mapping[str, Any]) -> Measured:
    """The first dig's areas and grade depth, read off the run's inputs, and the stock of the bed it works."""
    dig = dredging["actions"][0]
    return Measured(
        dredging["measured"], kind="dredge",
        reads={"areas": {"dredge_area": dig["field"], "dump_area": dig["dump"]}, "grade_depth_m": dig["depth"]},
        asked={"dug_area": dig["field"], "stock_m": bed["LAYERS_INITIAL_THICKNESS"][0]})


class BareTelemacWorkflow(BareWorkflow):
    engine = "telemac"

    @cached_property
    def interface(self) -> Interface | None:
        body = self.steering
        if body.MODULE != "telemac2d":
            if body.MODULE not in {"artemis", "tomawac", "telemac3d"}:
                return None
            names = {"artemis": ("wave_height_m", "reflection_coef", "barrier_width_m", "transect_length_m", "open_depth_threshold_m"),
                     "tomawac": ("seed", "open_depth_threshold_m"),
                     "telemac3d": ("seed", "warm_temp_c", "cold_temp_c", "thermocline_depth_m")}[body.MODULE]
            held = tuple(Input(name=name).stated() if name in {"seed", "reflection_coef"} else Input(name=name) for name in names)
            if body.MODULE == "artemis":
                held += (GRADE,)
            rows = hydrate((*held, RESOLUTION), (body.dictionary_dir(), body.MODULE), body.MODULE)
            rows = tuple(replace(row, default=None) for row in rows)
            return Interface(TelemacWorkflow, body, (*rows, Input(EXTENT, name="extent"),
                Input(DOMAIN, name="domain"), Input(BED, name="bed"), Input(LEVEL, name="level"),
                Input(WAVE, name="wave"), Input(OBSERVE, name="observe"),
                Input(name="structure", geometry="polyline").stated(), EVENT_TIME, _SUPPLIED_MESH),
                _placements, attachments=frozenset({"coupling", "COUPLING_WITH"}), vocabulary=VOCABULARY,
                sensitivity_lever="NUMBER_OF_HORIZONTAL_LEVELS" if body.MODULE == "telemac3d" else "mesh_resolution_m")
        defaults = hydrate((
            Input(name="pour_point"),
            Input(name="curve_number").stated(),
            Input(name="steep_slope_correction", type=bool).stated(),
            Input(name="release"),
            Input(name="outfall_coords"),
            Input(name="oil_type"),
            Input(name="oil_release_step"),
            Input(name="cover_threshold"),
            Input(name="open_depth_threshold_m"),
            Input(name="spill_duration_s"),
            Input(name="decaying_substance").stated(),
            Input(name="sediment_gradation").stated(),
            Input(name="seed").stated(),
            Input(name="do_standard_mgl"),
            Input(name="seed_point").stated(),
            *(Input(name=name) for name in ("design_depth_m", "trigger_depth_m", "dredge_start_s", "dredge_end_s",
                                           "dredge_repeat_s", "dig_rate_m_per_s", "dump_rate_m_per_s", "min_volume_m3")),
            RESOLUTION,
            MAX_EDGE,
        ), (body.dictionary_dir(), body.MODULE), body.MODULE)
        values = tuple(replace(row, default=None) for row in defaults)
        return Interface(TelemacWorkflow, body, (*values,
            Input(EXTENT, name="extent"),
            Input(WAVE, name="wave"),
            Input(DOMAIN, name="domain"),
            Input(BED, name="bed"),
            Input(DISCHARGE, name="discharge"),
            Input(LEVEL, name="level"),
            Input(name="rivers", geometry="polyline"),
            Input(name="landcover", geometry="raster"),
            Input(LINE, name="line"),
            Input(OBSERVE, name="observe"),
            Input(WEATHER, name="weather"),
            Input(CLOUD, name="cloud"),
            Input(name="dredge_area", geometry="polygon"),
            Input(name="dump_area", geometry="polygon"),
            Input(name="curve_numbers", geometry="raster"),
            Input(RAIN, name="rain"),
            Input(SOIL, name="soil").find("soil"),
            EVENT_TIME, _SUPPLIED_MESH,
        ), _placements, attachments=frozenset({"coupling", "COUPLING_WITH"}), vocabulary=VOCABULARY)

    def sheet_doc(self) -> str:
        body = self.steering
        processor = body.slot(body.PARTITION_KEYWORD)
        return f"Sheet: {body.MODULE}. State the process count with {processor.keyword}."

    def wrappers(self) -> tuple[type, ...]:
        own = self.steering
        return (own, *(wrapper for module, wrapper in WRAPPERS.items()
                        if module != own.MODULE and "coupling" in own.COMPOSITES
                        and f"{module.upper()}_STEERING_FILE" in own.MODULE_INPUT))

    def _read(self, path: Path, work: Path) -> tuple[dict, tuple[str, ...]]:
        values, files = import_steering(path, self.steering.MODULE, work)
        return {self.input(name).name: value for name, value in values.items()}, files

    def open_inputs(self, case: Any, values: Mapping[str, Any]) -> tuple[dict, dict, dict]:
        values = dict(values)
        locations = native_files(values.pop("files", {}))
        imported: dict[str, Any] = {}
        taken: dict[str, Any] = {}
        steering = values.get("steering")
        if steering:
            steering = str(steering)
            held, taken["steering"] = case.take(steering)
            values["steering"] = held
            source = Path(steering).expanduser() if not urlsplit(steering).scheme else None
            with tempfile.TemporaryDirectory(dir=case.root) as scratch:
                imported, files = self._read(case.path(held), Path(scratch))
            for keyword in files:
                name = imported[self.input(keyword).name]
                if source is not None and isinstance(name, str) and name.strip() and name not in locations:
                    locations[native_name(name)] = str(source.parent / name)
        if locations:
            values["files"] = {}
            for name, location in locations.items():
                uri, taken[f"files:{name}"] = case.take(str(location))
                values["files"][name] = uri
        return values, taken, imported

    async def filled(self, wire: Mapping[str, Any], **options: Any) -> Fill:
        steering = wire.get("steering")
        if not steering:
            return await super().filled(wire, **options)
        if not isinstance(steering, str) or not steering.startswith("s3://"):
            return Fill(self, inputs={"steering": Verdict(
                REJECTED, code="TELEMAC_NATIVE_STEERING",
                reason="Steering must be a case file or a staged object URI.")})

        def read() -> dict:
            from trid3nt.sources.cache import read_object_bytes_s3

            from ...solver.staging import new_rundir

            work = new_rundir(new_ulid(), stem=self.engine)
            try:
                path = work / "source.cas"
                path.write_bytes(read_object_bytes_s3(steering))
                return self._read(path, work)[0]
            finally:
                discard_run(work.name, self.engine, stem=self.engine)

        try:
            imported = await asyncio.to_thread(read)
        except (CasParseError, SlotRefused) as error:
            return Fill(self, inputs={"steering": Verdict(
                REJECTED, code=getattr(error, "error_code", "TELEMAC_NATIVE_STEERING"),
                reason=str(error))})
        own = dict(wire.get("keywords") or {})
        asserted = {self.input(name).name for name in own}
        file_values = {name: value for name, value in imported.items() if name not in asserted and name not in wire}
        state = await super().filled({**wire, "keywords": {**file_values, **own}}, **options)
        for name in file_values.keys() & state.inputs.keys():
            state.inputs[name] = replace(state.inputs[name], origin=Origin.FILE, source=steering)
        return state

    def _answers(self, state: Fill) -> tuple[dict, dict, list]:
        own, coupled = self.floor(state.keywords)
        held = state.inputs.get("coupling")
        declarations = bare_coupling(self.steering, held.value) if held and held.value is not None else []
        named = {name.strip().lower() for name in str(own.get("COUPLING_WITH") or "").split(";") if name.strip()}
        missing = set(coupled) - ({body["module"] for body in declarations} | named)
        if missing:
            values = ", ".join(f"{module}: {name}" for module in sorted(missing) for name in sorted(coupled[module]))
            raise SlotRefused(f"State COUPLING WITH to attach {', '.join(sorted(missing))}, or clear {values}.")
        if declarations:
            if {"coupling", "COUPLING_WITH", *(f"{b['module'].upper()}_STEERING_FILE" for b in declarations)} & own.keys():
                raise SlotRefused("State each body once using the coupling input.")
            own["coupling"] = declarations
        elif coupled:
            declarations = bare_coupling(self.steering, [
                {"module": module, "steering": own.pop(f"{module.upper()}_STEERING_FILE", None),
                 **({"process": own.pop("WATER_QUALITY_PROCESS", None)} if module == "waqtel" else {})}
                for module in sorted(named)])
            own.pop("COUPLING_WITH")
            own["coupling"] = declarations
        return own, coupled, declarations

    def judged(self, state: Fill) -> dict[str, Verdict]:
        refused = super().judged(state)
        try:
            own, _, _ = self._answers(state)
        except SlotRefused as error:
            return {**refused, "coupling": Verdict(REJECTED, code="TELEMAC_COUPLING_REFUSED", reason=str(error))}
        body = self.steering
        required = {key for key, slot in body.MODULE_INPUT.items() if slot.is_required}
        required.update({"GEOMETRY_FILE", "BOUNDARY_CONDITIONS_FILE", body.RESULT_KEYWORD})
        required.update(name for name in body.CLOCK if body.slot(name).is_open)
        if body.CADENCE:
            required.add(body.CADENCE)
        for key in sorted(required):
            if own.get(key) not in (None, ""):
                continue
            slot = body.slot(key)
            refused[key] = Verdict(MISSING, code="TELEMAC_SHEET_INCOMPLETE", reason=f"State {slot.keyword}.")
        return refused

    async def prepare(self, state: Fill) -> Deck:
        env = production(state)
        own, coupled, _ = self._answers(state)
        run_id = new_ulid()
        staged: dict[str, Any] = {}
        files = native_files(env.run.get("files"))
        inputs = []
        for name, uri in files.items():
            if not uri.startswith("s3://"):
                raise TelemacError("A deck input must be a relative file with a staged URI.",
                                   error_code="TELEMAC_NATIVE_FILES")
            inputs.append({"dest": name, "gs_uri": uri})

        async def write(sheet: TelemacSheet) -> None:
            result = sheet.stated().get(sheet.body.RESULT_KEYWORD)
            if not result:
                name = sheet.body.slot(sheet.body.RESULT_KEYWORD).keyword
                raise TelemacError(f"State {name} to name the result file.", error_code="TELEMAC_RESULT_UNSTATED")
            results = [native_name(result)]
            for row in sheet.filled.values():
                if row.slot.file_role == "output" and row.value and row.value not in results:
                    results.append(native_name(row.value))
            coupling = sheet.stated().get("COUPLING_WITH")
            staged.update(await stage(
                sheet, run_id=run_id, mesh_inputs=inputs, outputs=[*results, *_ALWAYS_READABLE],
                results=results, prefix=self.engine,
                server_facts={"name": self.name, "utm_epsg": env.run.get("epsg")},
                coupling=str(coupling).split(";")[0].strip().lower() if coupling else None,
                preserve_printouts=True))

        try:
            env.run["sheet"] = await fill_sheet(
                engine=self.engine, floor=lambda *_: (own, coupled), steering=self.steering,
                produced=env.run, params={}, workflow=self.name, title="", keywords={}, write=write)
        except BaseException:
            await asyncio.to_thread(discard_run, run_id, self.engine, stem=self.engine)
            raise
        return Deck(state=state, run_id=run_id, prefix=self.engine, staged=staged)

    async def solve(self, deck: Deck) -> RunResult:
        from .engine import solve_case

        if not deck.staged["case"]["server_facts"].get("utm_epsg"):
            return await self._solve_native(deck, solve_case)
        from ...solver.stop import SolveStopped

        sheet = deck.state.env.run["sheet"]

        async def products(solved: Mapping[str, Any], partial: str | None = None):
            return await publish_outputs(run=solved, outputs=[], captions={}, params={}, partial=partial)

        try:
            solved = await run_sheet(
                sheet=sheet, staged=deck.staged, settled={"name": self.name}, dispatch=_DISPATCH,
                display=sheet.stated().get("ED_RESULT_FILE", ""))
        except SolveStopped as stop:
            await self.stopped(stop, {}, products)
        return RunResult(await products(solved), {"solve": solved})


_NATIVE = {"steering": NATIVE_STEERING, "files": NATIVE_FILES, "epsg": NATIVE_EPSG}
_ENTRIES = Path(__file__).with_name("entries.yaml")

#: The bare models of the engine, by name: each module body with the native inputs it takes.
DECLARED = {row.name: row for row in (
    Declared("telemac2d", BareTelemacWorkflow, {**_NATIVE, "coupling": COUPLING}, T2D, entries=_ENTRIES),
    Declared("telemac3d", BareTelemacWorkflow, {**_NATIVE, "coupling": COUPLING}, T3D, entries=_ENTRIES),
    Declared("artemis", BareTelemacWorkflow, _NATIVE, ART, entries=_ENTRIES),
    Declared("tomawac", BareTelemacWorkflow, _NATIVE, WAC, entries=_ENTRIES),
)}
