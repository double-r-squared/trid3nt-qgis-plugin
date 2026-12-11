"""A MODFLOW model authored or loaded through its native package layout."""

from __future__ import annotations

import asyncio
import shlex
import tempfile
from dataclasses import replace
from functools import cached_property
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any, Mapping
from urllib.parse import urlsplit

from trid3nt_contracts import new_ulid
from trid3nt_contracts.common import Origin

from trid3nt.inputs.input import Input, hydrate
from trid3nt.inputs.slots import BED, CONDUCTIVITY, DOMAIN, OBSERVE, THICKNESS, WATER_TABLE
from trid3nt.mesh.tool import mesh_op, tool

from ...runtime.bare import NATIVE_EPSG, BareWorkflow, Declared, NativeResult
from ...runtime.fill import ACCEPTED, MISSING, REJECTED, Fill, Verdict, production
from ...runtime.workflow import Deck, RunResult
from ...runtime.interface import Interface
from ...runtime.module import SlotRefused
from ...runtime.sheet import Filled, Provenance
from ...solver.staging import discard_run, new_rundir, stage_run
from .authoring import native
from .authoring.simulation import _REQUIRED_PACKAGES
from .errors import ModflowError
from .modules import COUPLED_BODIES, GWE, GWF, GWT, PRT
from .workflow import (ModflowWorkflow, _DISPATCH as _DISPATCH, _SUPPLIED_MESH,
                       _validated, transport_refusal)
from ...runtime.workflow import EVENT_TIME
from ...mesh.recipe import RESOLUTION

NATIVE_SIMULATION = Input(type=str, desc=(
    "Existing mfsim.nam on the SDK or the URI of a staged ZIP of the native simulation.")).stated()


#: Triangles over the domain, the bed painted on their nodes.
BED_TRIANGLES = tool.build_mesh(
    mesher="triangle", kind="unstructured_tri", extent="domain",
    resolution_m="mesh_resolution_m", ops=[mesh_op("set_bed", source="bed")],
)

#: Where each name a template document may call or assign is imported from.
VOCABULARY: Mapping[str, str] = MappingProxyType({
    "layered_conductivity": "trid3nt.inputs",
    "mass_balance": "trid3nt.runtime.primitives",
    "series": "trid3nt.runtime.primitives",
    "BED_TRIANGLES": __name__,
})


class BareModflowWorkflow(BareWorkflow):
    engine = "modflow"

    @cached_property
    def interface(self) -> Interface:
        body = self.steering
        values = hydrate((
            Input(name="drain_conductance"),
            Input(name="lake_bottom").stated(),
            Input(name="lake_leakance").stated(),
            Input(name="river_bottom").stated(),
            Input(name="river_leakance").stated(),
            Input(name="stream_width").stated(),
            Input(name="stream_bed_thickness").stated(),
            Input(name="stream_bed_k").stated(),
            Input(name="stream_manning").stated(),
            Input(name="well").stated(),
            Input(name="well_rate").stated(),
            Input(name="source_rate"),
            Input(name="source_concentration"),
            Input(name="background_concentration"),
            Input(name="porosity"),
            Input(name="longitudinal_dispersivity"),
            Input(name="transverse_dispersivity"),
            Input(name="snapshot"),
            Input(name="solute"),
            Input(name="until"),
            Input(name="time_steps"),
            Input(name="layers").stated(),
        ), (body.dictionary_dir(), body.MODULE), body.MODULE)
        return Interface(ModflowWorkflow, body, (*values,
            Input(DOMAIN, name="domain"),
            Input(BED, name="bed", desc=(
        "The land surface: the terrain the mesh paints, which the aquifer's top "
        "is and the streams drain at. A DEM, or a depth in metres below the "
        "model's zero for a flat surface.")),
            Input(THICKNESS, name="thickness", desc=(
        "Saturated aquifer thickness, a number or raster; ThicknessBelowSurface(value) states total thickness below the land surface.")).find(
        "aquifer property", of="aquifer_saturated_thickness"),
            Input(CONDUCTIVITY, name="conductivity", desc=(
        "Hydraulic conductivity as a number, raster, or paired layers and surfaces; Transmissivity(value) states transmissivity.")).find(
        "aquifer property", of="aquifer_hydraulic_conductivity"),
            Input(WATER_TABLE, name="water_table", desc=(
        "Starting water-table elevation on the run's vertical frame; DepthBelowSurface(value) states depth below the land surface.")).find(
        "groundwater level", of="water_table_elevation"),
            Input(name="recharge", geometry="raster", desc=(
        "What reaches the water table over the domain: a number in metres per "
        "day, or a raster publishing its unit; unfilled, the source publishing "
        "groundwater_recharge here.")),
            Input(name="streams", geometry="polyline", desc=(
        "The streams that drain the aquifer: the NHDPlus flowline network over the domain, each line a drain "
        "at the land surface, or where stream_width is stated a routed stream whose slope is the flowline's own; "
        "unfilled, the source publishing the flowline network here.")),
            Input(name="waterbodies", geometry="polygon", empty_allowed=True, desc=(
        "The lakes, ponds and reservoirs of the domain as polygons; unfilled, the source publishing "
        "waterbodies here, and absent where none does. Each one holding a cell centre of the mesh is a lake "
        "that exchanges water with the aquifer, and where stream_width is stated and streams carries the tags "
        "mark_lake_outlets writes also discharges into the stream line leaving it; one smaller than the mesh is "
        "skipped and said.")),
            Input(name="river_areas", geometry="polygon", empty_allowed=True, desc=(
        "The rivers wide enough to have two banks, as the polygons NHD maps their water surface in; unfilled, the "
        "source publishing river areas here, and absent where none does. Every solved cell a polygon overlaps is a "
        "river cell, exchanging with the aquifer over the river's measured area in it, in place of the drain of a "
        "flowline running through it; a cell whose DEM pixels show no flat water level is left out and said.")),
            Input(name="source", geometry="polygon", desc=(
        "The polygon the effluent infiltrates over, as a drawn shape or a "
        "layer: the beds of the release. The run places the source on the "
        "cells whose centres it holds.")),
            Input(OBSERVE, name="observe", desc=(
        "A well's measured value the solved model is checked against at the "
        "well's own cell: a point layer of wells reporting it; unfilled, the "
        "measured groundwater levels here, or for a solute the measured "
        "concentrations at the snapshot, every well reporting it.")),
            RESOLUTION, EVENT_TIME, _SUPPLIED_MESH,
        ), attachments=frozenset(COUPLED_BODIES), vocabulary=VOCABULARY)

    def wrappers(self) -> tuple[type, ...]:
        return (self.steering, GWT, GWE, PRT)

    def open_inputs(self, case: Any, values: Mapping[str, Any]) -> tuple[dict, dict, dict]:
        source = values.get("simulation")
        if not source:
            return super().open_inputs(case, values)
        with tempfile.TemporaryDirectory(dir=case.root) as directory:
            work = Path(directory)
            if urlsplit(str(source)).scheme:
                uri, pin = case.take(str(source))
                simulation = native.unpack(case.path(uri), work)
            else:
                simulation = native.load(Path(source))
                simulation.pack(work / "simulation.zip")
                uri, pin = case.take(str(work / "simulation.zip"))
                pin["request"] = str(source)
            first_flow = next((simulation.values[name] for name, module in simulation.modules.items()
                               if module == "gwf"), {})
            rows = {key: value for packages in (simulation.values[""], first_flow)
                    for fields in packages.values() for key, value in fields.items()}
        return {**values, "simulation": uri}, {"simulation": pin}, rows

    def judged(self, state: Fill) -> dict[str, Verdict]:
        refused = super().judged(state)
        own, coupled = self.floor(state.keywords)
        if self._states("EXPLICIT_TRANSPORT", False):
            if reason := transport_refusal(own, coupled):
                return {**refused, "Transport": Verdict(REJECTED, reason=reason, code="MODFLOW_COUPLING_REFUSED")}
        try:
            own, coupled = self._values(own, coupled)
        except SlotRefused as error:
            return {**refused, "Transport": Verdict(REJECTED, reason=str(error), code="MODFLOW_COUPLING_REFUSED")}
        if "simulation" in state.inputs:
            return refused
        grids = {name.partition("_")[0] for name in own} & {"DIS", "DISV", "DISU"}
        if len(grids) != 1:
            refused["grid"] = Verdict(MISSING, code="MODFLOW_GRID_UNSTATED",
                                      reason="State exactly one native grid using DIS, DISV or DISU keywords.")
        for body in self.wrappers():
            if body is self.steering:
                held = own
                packages = {"IC", "NPF", "TDIS", "IMS"} | grids
            elif body.MODULE in coupled:
                held = coupled[body.MODULE]
                packages = set(_REQUIRED_PACKAGES[body.MODULE])
            else:
                continue
            packages |= {name.partition("_")[0] for name in held} - {"NAM"}
            for key, slot in body.MODULE_INPUT.items():
                if slot.is_required and key.partition("_")[0] in packages and key not in held:
                    name = key if body is self.steering else f"{body.MODULE}: {key}"
                    refused[name] = Verdict(MISSING, code="MODFLOW_KEYWORD_UNSTATED",
                                           reason=f"State {name}.")
        return refused

    async def prepare(self, state: Fill) -> Deck:
        env = production(state)
        run_id = new_ulid()
        work = new_rundir(run_id, stem=self.engine)
        own, coupled = self._values(*self.floor(state.keywords))
        supplied = env.run.get("simulation")

        def author() -> tuple[native.NativeSimulation, list[str]]:
            if supplied:
                from trid3nt.sources.cache import read_object_bytes_s3

                if not isinstance(supplied, str) or not supplied.startswith("s3://"):
                    raise ModflowError("simulation must be an uploaded object or case file.",
                                       error_code="MODFLOW_NATIVE_SIMULATION_UNREAD")
                with tempfile.TemporaryDirectory(dir=work.parent) as directory:
                    archive = Path(directory) / "simulation.zip"
                    archive.write_bytes(read_object_bytes_s3(supplied))
                    imported = native.unpack(archive, work)
                if own or coupled:
                    imported = native.override(imported, own, coupled)
            else:
                imported = native.author(work, own, coupled)
            _validated(work)
            return imported, _outputs(imported)

        try:
            imported, outputs = await asyncio.to_thread(author)
            grid = await asyncio.to_thread(native.mapping_grid, work) if env.run.get("epsg") else None
            if supplied:
                for name, packages in imported.values.items():
                    for package, fields in packages.items():
                        for key, value in fields.items():
                            module = imported.modules.get(name, "gwf")
                            if key in (own if module == "gwf" else coupled.get(module, {})):
                                continue
                            state.inputs[f"{name or 'simulation'}/{package}: {key}"] = Verdict(
                                ACCEPTED, value, origin=Origin.FILE, source=supplied)
            staged = await stage_run(
                work, run_id, module="gwf", steering="mfsim.nam", results=["mfsim.lst"],
                outputs=[*outputs, "mfsim.lst", "modflow_metrics.json"], mesh_inputs=[],
                prefix=self.engine, sheet={}, server_facts={"name": self.name, "utm_epsg": env.run.get("epsg")},
                result_basename=next(iter(outputs), "mfsim.lst"), check=_check_native)
            return await self.review_native(Deck(state, run_id=run_id, prefix=self.engine, staged=staged,
                                                 held={"grid": grid, "values": imported.values} if grid else {}))
        except BaseException:
            await asyncio.to_thread(discard_run, run_id, self.engine, stem=self.engine)
            raise

    def _values(self, own: dict, coupled: dict) -> tuple[dict, dict]:
        transport = own.pop("Transport", None)
        if transport is not None:
            _, named = self.steering.COMPOSITES["Transport"].apply(transport, {})
            if "gwt" in named:
                coupled["gwt"] = {**named["gwt"]["slots"], **coupled.get("gwt", {})}
        return own, coupled

    async def solve(self, deck: Deck) -> RunResult:
        from .engine import solve_case

        result = await self._solve_native(deck, solve_case)
        if not deck.held.get("grid"):
            return result
        result.value = await self._publish_grid(deck, result.results["solve"])
        return result

    async def _publish_grid(self, deck: Deck, solved: Mapping[str, Any]):
        import numpy as np

        from ...runtime.primitives import publish_reads
        from ...runtime.sheet import reference_time
        from .modules.outputs import Solved
        from .workflow import _record, _table

        topology = deck.held["grid"]
        values = deck.held["values"]
        stated = {key: value for group in (values[""], values[topology["model"]])
                  for package in group.values() for key, value in package.items()}
        units = stated.get("DIS_LENGTH_UNITS")
        if units and "DISV_LENGTH_UNITS" not in stated:
            stated["DISV_LENGTH_UNITS"] = units
        body = self.steering
        fields = {name: Filled(slot=body.slot(name), value=value, provenance=Provenance(Origin.FILE))
                  for name, value in stated.items() if name in body.MODULE_INPUT}
        sheet = body.sheet(fields, {}, {})
        grid = SimpleNamespace(**{key: np.asarray(value) for key, value in topology.items()
                                  if key != "model"})
        if "OC_HEAD_FILERECORD" not in fields:
            return NativeResult(run_id=solved["run_id"], uri=solved["uri"])
        if "TDIS_TIME_UNITS" not in fields:
            return NativeResult(run_id=solved["run_id"], uri=solved["uri"],
                                notes=["State TDIS_TIME_UNITS to publish time-varying grid outputs."])
        run = {**solved, "sheet": sheet, "mesh": {}, "module": "gwf", "name": self.name,
               "reference_time": reference_time(None, solved)}
        return await publish_reads(
            engine=self.engine, run=run, outputs=[], captions={}, params={}, anchors=[],
            solved=lambda _: Solved(run, body, grid=grid),
            table=lambda open_model: _table(open_model, "gwf", ()), record=_record)

    def _inputs(self, run: RunResult, supplied: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        native = {name: verdict for name, verdict in run.inputs.items() if "/" in name}
        inputs = super()._inputs(replace(run, inputs={name: verdict for name, verdict in run.inputs.items()
                                                     if name not in native}), supplied)
        return {**inputs, **{name: {"value": row.value, "origin": row.origin.value, "source": row.source}
                             for name, row in native.items()}}


def _outputs(imported: native.NativeSimulation) -> list[str]:
    outputs = set()
    for name in imported.files:
        if Path(name).suffix.lower() not in {".oc", ".nam", ".obs"}:
            continue
        for line in (imported.root / name).read_text().splitlines():
            if "FILEOUT" not in line.upper():
                continue
            words = shlex.split(line, comments=True)
            for key, value in zip(words, words[1:]):
                if key.upper() == "FILEOUT" and not Path(value).is_absolute() and ".." not in Path(value).parts:
                    outputs.add(value)
    return sorted(outputs)


def _check_native(work: Path, *, inputs: list[dict[str, str]], **_: Any) -> None:
    from .authoring.staged_check import _inputs_match_the_staged

    _inputs_match_the_staged(work, inputs)


#: The bare model of the engine; its keywords are explicit transport's, so a transport body is refused unless stated whole.
DECLARED = {"mf6_gwf": Declared(
    "mf6_gwf", BareModflowWorkflow, {"simulation": NATIVE_SIMULATION, "epsg": NATIVE_EPSG}, GWF,
    declares={"EXPLICIT_TRANSPORT": True}, entries=Path(__file__).with_name("entries.yaml"))}
