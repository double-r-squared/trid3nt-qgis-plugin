"""Build a GeoClaw rundata tree from the caller's native statements."""

from __future__ import annotations

import asyncio
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from trid3nt_contracts import new_ulid

from trid3nt.inputs.input import Input
from trid3nt.inputs.point import Point
from trid3nt.inputs.slots import BED, DOMAIN, EXTENT
from trid3nt.mesh.tool import mesh_op, tool
from trid3nt.runtime.match import Need, match, sources_with_coverage

from ...runtime.bare import NATIVE_FILES, BareWorkflow, Declared, native_files
from ...runtime.fill import MISSING, Fill, Verdict, production
from ...runtime.interface import Interface
from ...runtime.module import keyword_floor
from ...runtime.workflow import Deck, RunResult
from ...solver.staging import discard_run
from .modules import GEO
from .workflow import _DISPATCH as _DISPATCH, GeoclawWorkflow, fill_sheet, publish_outputs, stage_sheet

VERTICAL_FRAME = Input(type=str, desc="The datum the stated topography and water levels are measured on.").stated()


def _grid(ratios: list[int], regions: list) -> object:
    """The level-1 grid over ``extent`` refined by ``ratios`` per finer level, flagged by ``regions``."""
    return tool.build_mesh(mesher="claw_grid", kind="amr_grid", extent="extent", resolution_m="level1_cell_m",
                           build={"refinement_ratios": ratios}, ops=regions)


#: Seven levels, 4' -> 2' -> 24" -> 12" -> 6" -> 3" -> 1": the whole grid to level 2, the rupture's sea at level 4
#: while it moves, the sea to the coast to level 4, and the coast at the finest level from t = 0. The source sea
#: stays refined for 10 s of a static rupture, or until a stated kinematic rupture ends.
TSUNAMI_MESH = _grid([2, 5, 2, 2, 2, 3], [
    mesh_op("flagregion", name="Region_domain", minlevel=1, maxlevel=2, t1=0.0, t2=1.0e9, extent="extent"),
    mesh_op("flagregion", name="Region_dtopo", minlevel=4, maxlevel=4, t1=0.0, t2=10.0, extent="source",
            with_rupture=True),
    mesh_op("flagregion", name="Region_12sec", minlevel=3, maxlevel=4, t1=10.0, t2=1.0e9, extent="approach"),
    mesh_op("flagregion", name="Region_coast", minlevel=7, maxlevel=7, t1=0.0, t2=1.0e9, extent="domain"),
])

#: Five levels: every level but the finest may be flagged anywhere (by the wave, the speed, the wind and the
#: distance from the eye), and the coast is held at the finest from the first instant.
STORM_SURGE_MESH = _grid([2, 2, 2, 6], [
    mesh_op("flagregion", name="Region_domain", minlevel=1, maxlevel=4, t1=-1.0e9, t2=1.0e9, extent="extent"),
    mesh_op("flagregion", name="Region_coast", minlevel=5, maxlevel=5, t1=-1.0e9, t2=1.0e9, extent="domain"),
])

#: Where each name a template document may call or assign is imported from.
VOCABULARY: Mapping[str, str] = MappingProxyType({"TSUNAMI_MESH": __name__, "STORM_SURGE_MESH": __name__})

_SEED = Input(name="seed", type=Point, desc=(
    "A point on the water off the coast: where the vertical datum offset is measured and where the "
    "gauge stands, as a Point; the pick's {coordinates, name} verbatim, a (lon, lat) pair or 'lat,lon'. "
    "An offset of a tidal datum exists at the water only, and the point is never moved.")).stated()


class BareGeoclawWorkflow(BareWorkflow):
    engine = "geoclaw"

    @cached_property
    def interface(self) -> Interface:
        return Interface(GeoclawWorkflow, self.steering, (
            Input(name="storm_name", type=str, desc=(
                "The name of the storm, as the IBTrACS archive spells it: 'IKE', 'KATRINA'. With the season it picks the "
                "one best track whose wind and pressure drive the run.")),
            Input(name="season", type=int, bounds=(1842, 2100), units="year", desc=(
                "The season (calendar year) of the storm; names are reused across years.")),
            _SEED,
            Input(name="level1_cell_m", type=float, units="m", desc=(
                "The level-1 cell edge along a meridian, in metres. The user's lever for how coarse the open sea is, "
                "and nothing refuses one.")),
            Input(EXTENT, name="extent"),
            Input(name="deep_bed", geometry="raster", desc=(
                "The coarse surface under the fine bed, over the whole grid: a raster or a layer name on the "
                "run's vertical frame; unstated, ETOPO 2022 is fetched over the grid.")),
            Input(name="initial_surface", desc=(
                "A water surface the run opens at, as a raster of surface elevation on the run's vertical frame: "
                "a source stated by the sea surface it raises, beside the sea-floor rupture; unstated, the sea opens flat.")).stated(),
            Input(EXTENT, name="source"),
            Input(EXTENT, name="approach"),
            Input(DOMAIN, name="domain"),
            Input(BED, name="bed", desc=(
                "The fine rung of the bed over the deep one: ONE bathymetry or survey raster, or a layer name, on the "
                "run's vertical frame - the engine takes the finest surface at each point, so the bed takes one surface; "
                "unfilled, the run matches a source of bathymetry.")),
        ), vocabulary=VOCABULARY, produced=("finite_fault", "sift_unit_sources", "storm_tracks"))

    def judged(self, state: Fill) -> dict[str, Verdict]:
        refused = super().judged(state)
        own, _ = keyword_floor(self.wrappers(), state.keywords)
        required = {key for key, slot in self.steering.MODULE_INPUT.items() if slot.is_required}
        required.update({"CLAW_LOWER", "CLAW_UPPER", "CLAW_NUM_CELLS"})
        for key in sorted(required - own.keys()):
            refused[key] = Verdict(MISSING, code="GEOCLAW_KEYWORD_UNSTATED", reason=f"State {key}.")
        if not (own.get("Topography") or own.get("TOPO_TOPOFILES")):
            lower, upper = own.get("CLAW_LOWER"), own.get("CLAW_UPPER")
            located = own.get("GEO_COORDINATE_SYSTEM") == 2 and lower is not None and upper is not None
            point = ({"lon": (lower[0] + upper[0]) / 2, "lat": (lower[1] + upper[1]) / 2}
                     if located else {})
            ranked = match(Need("topography", "bathymetry", **point), sources_with_coverage())
            refused["topography"] = Verdict(MISSING, code="DATA_SOURCE_UNSTATED",
                                             reason="State the topography source as TOPO_TOPOFILES or Topography.",
                                             remedies=tuple(row.fetcher for row in ranked.rows if not row.excluded))
        return refused

    async def prepare(self, state: Fill) -> Deck:
        env = production(state)
        run_id = new_ulid()
        staged = {}
        files = native_files(env.run.get("files"))

        async def write(sheet) -> None:
            staged.update(await stage_sheet(sheet=sheet, run_id=run_id, prefix=self.engine,
                                            name=self.name, assets=files))

        try:
            env.run["sheet"] = await fill_sheet(
                steering=self.steering, produced=env.run, params={}, workflow=self.name,
                title="", keywords=state.keywords, write=write)
        except BaseException:
            await asyncio.to_thread(discard_run, run_id, self.engine, stem=self.engine)
            raise
        return Deck(state, run_id=run_id, prefix=self.engine, staged=staged)

    async def solve(self, deck: Deck) -> RunResult:
        from .engine import solve_case
        from ...runtime.sheet import reference_time

        result = await self._solve_native(deck, solve_case)
        sheet = deck.state.env.run["sheet"]
        stated = sheet.stated()
        if stated.get("GEO_COORDINATE_SYSTEM") == 2 and stated.get("FGMAX_FGMAX_GRIDS"):
            solved = result.results["solve"]
            result.value = await publish_outputs(
                run={**solved, "module": sheet.module, "reference_time": reference_time(None, solved)},
                sheet=sheet, outputs=[], captions={}, params={})
        return result


DECLARED = {"geoclaw": Declared(
    "geoclaw", BareGeoclawWorkflow, {"files": NATIVE_FILES, "vertical_frame": VERTICAL_FRAME}, GEO,
    entries=Path(__file__).with_name("entries.yaml"))}
