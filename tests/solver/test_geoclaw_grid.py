"""The GeoClaw grid recipe on the mesh front.

Offline. Pinned: chile2010's grid stated as a recipe yields the grid keywords its
own setrun states and writes the same .data set byte for byte; the mesh gate's
card names the finest cell and the cell count per level; a topofile that does not
cover the level-1 box refuses naming both grids, under both header registrations;
a flagregion above the levels the ratios give and a grid keyword stated beside the
recipe refuse by name.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from trid3nt.render import emission as pe
from trid3nt.mesh import gate as mesh_gate
from trid3nt.mesh.meshers import MeshToolError
from trid3nt.mesh.session import MeshSession
from trid3nt.mesh.tool import mesh_op, tool
from trid3nt.engines.geoclaw.authoring import (
    check_topofile,
    check_topofiles,
    grid_keywords,
)
from trid3nt.engines.geoclaw.authoring.grid import covered_by
from trid3nt.engines.geoclaw.authoring.rundata import serialize
from trid3nt.engines.geoclaw.errors import GeoclawError
from trid3nt.engines.geoclaw.modules import GEO
from trid3nt.runtime.sheet import fill

_AUTHORING = Path(__file__).with_name("test_geoclaw_authoring.py")
_spec = importlib.util.spec_from_file_location("geoclaw_authoring_sheet", _AUTHORING)
_sheet_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_sheet_module)

#: chile2010's level-1 box, and the metre edge of its 2 degree cell along a meridian.
_CHILE_BOX = (-120.0, -60.0, -60.0, 0.0)
_CHILE_CELLS = [30, 30]
_COAST = dict(name="coast", minlevel=2, maxlevel=3, t1=0.0, t2=10000.0,
              extent=(-77.0, -40.0, -67.0, -30.0))
_GRID_KEYS = ("CLAW_LOWER", "CLAW_UPPER", "CLAW_NUM_CELLS", "AMR_AMR_LEVELS_MAX",
              "AMR_REFINEMENT_RATIOS_X", "AMR_REFINEMENT_RATIOS_Y",
              "AMR_REFINEMENT_RATIOS_T")


def _recipe(*ops, box=_CHILE_BOX, cells=_CHILE_CELLS, ratios=(2, 6)):
    return tool.build_mesh(mesher="claw_grid", extent=box,
                           build={"num_cells": list(cells), "refinement_ratios": list(ratios)},
                           ops=list(ops))


_CHILE_REGIONS = (
    mesh_op("flagregion", name="region1", minlevel=3, maxlevel=3, t1=0.0, t2=10000.0,
            extent=(-77.0, -40.0, -67.0, -30.0)),
    mesh_op("flagregion", name="region2", minlevel=3, maxlevel=3, t1=8000.0, t2=26000.0,
            extent=(-90.0, -30.0, -80.0, -15.0)))


def _accepted(tmp_path, *ops, **over):
    return MeshSession(_recipe(*ops, **over), workdir=tmp_path).accept()


def _stage(rundir: Path) -> None:
    rundir.mkdir(parents=True, exist_ok=True)
    (rundir / _sheet_module._TOPO).write_bytes(b"staged topography\n")
    (rundir / _sheet_module._DTOPO).write_bytes(b"staged dtopography\n")


def test_chile_grid_as_a_recipe_states_the_setrun_grid_keywords(tmp_path):
    keywords = grid_keywords(_accepted(tmp_path, *_CHILE_REGIONS))

    for name in (*_GRID_KEYS, "FLAGREGION_FLAGREGIONS"):
        assert keywords[name] == _sheet_module._CHILE[name], name


def test_chile_with_the_recipes_grid_writes_the_same_data_files(tmp_path):
    grid = grid_keywords(_accepted(tmp_path, *_CHILE_REGIONS))
    own = {k: v for k, v in _sheet_module._CHILE.items()
           if k not in (*_GRID_KEYS, "FLAGREGION_FLAGREGIONS")}
    original, recipe = tmp_path / "original", tmp_path / "recipe"
    _stage(original)
    _stage(recipe)

    wrote = serialize(fill(GEO, **_sheet_module._CHILE), original)["written"]
    serialize(fill(GEO, **own, **grid), recipe)

    assert len(wrote) == 16
    assert all((original / name).read_bytes() == (recipe / name).read_bytes()
               for name in wrote)


def test_old_style_regions_stated_beside_a_recipe_refuse_pointing_at_flagregion(tmp_path):
    with pytest.raises(GeoclawError) as caught:
        grid_keywords(_accepted(tmp_path), {"REGION_REGIONS"})

    assert caught.value.error_code == "GEOCLAW_REGION_REGIONS_UNSUPPORTED"
    assert "FLAGREGION_FLAGREGIONS" in str(caught.value)


def test_a_flagregion_op_lands_as_the_flagregion_record(tmp_path):
    art = _accepted(tmp_path, mesh_op("flagregion", **_COAST))

    record = grid_keywords(art)["FLAGREGION_FLAGREGIONS"]

    assert record == [["coast", 2, 3, 0.0, 10000.0, 1,
                       [-77.0, -67.0, -40.0, -30.0]]]
    wrote = tmp_path / "run"
    serialize(fill(GEO, CLAW_NUM_OUTPUT_TIMES=2, CLAW_TFINAL=3600.0,
                   FLAGREGION_FLAGREGIONS=record), wrote)
    assert "'coast'" in (wrote / "flagregions.data").read_text()


class _Emitter:
    session_id = "sess-claw-grid"

    def __init__(self):
        self.sent = []

    async def send_envelope(self, message_type, payload):
        self.sent.append(payload)

    async def add_loaded_layer(self, layer):
        pass

    async def emit_map_command(self, name, payload):
        pass


@pytest.mark.asyncio
async def test_the_probe_warnings_name_the_finest_cell_and_the_cells_per_level(tmp_path, monkeypatch):
    from trid3nt.inputs import review

    fake = _Emitter()
    monkeypatch.setattr(pe, "current_emitter", lambda: fake)
    session = MeshSession(_recipe(mesh_op("flagregion", **_COAST)), workdir=tmp_path)
    token = review.bind_warnings()
    try:
        await mesh_gate.gate_mesh_build(session, tool_name="geoclaw_probe")
        warned = [caution.text for caution in review.take_warnings()]
    finally:
        review.unbind_warnings(token)

    assert any("finest cell 18553.3 m meridian x 16067.7 m parallel = 600.00 arc-seconds" in text for text in warned)
    assert any("level-1 grid 30 x 30 cells" in text for text in warned)
    assert any("level[2] 100 cells forced, up to 100 allowed" in text for text in warned)
    assert any("level[3] 0 cells forced, up to 3600 allowed" in text for text in warned)


def _copalis_ops():
    ops = [mesh_op("flagregion", name="a", minlevel=1, maxlevel=2, t1=0.0, t2=1e9, extent=(-128.5, 45.0, -123.5, 49.0)),
           mesh_op("flagregion", name="b", minlevel=4, maxlevel=4, t1=0.0, t2=10.0, extent=(-126.6, 45.5, -124.0, 48.5)),
           mesh_op("flagregion", name="c", minlevel=3, maxlevel=4, t1=10.0, t2=1e9, extent=(-126.6, 46.27, -124.0, 47.68)),
           mesh_op("flagregion", name="d", minlevel=7, maxlevel=7, t1=0.0, t2=1e9, extent=(-124.195, 47.11, -124.155, 47.145))]
    return ops


# The topofile set's NODE extent must cover the level-1 box plus its one-cell
# margin, to within half a topofile cell (a corner header's first node is half a
# cell in from xll; a centre header's first node IS xll) and no further. Domain
# (-12,12)^2; cell 0.5, so the padded box is (-12.5,12.5)^2.
_BOX = (-12.0, -12.0, 12.0, 12.0)


def _header(registration, ncols, xll=-12.25, cellsize=0.5):
    return {"ncols": ncols, "nrows": ncols, "cellsize": cellsize, "xll": xll,
            "yll": xll, "registration": registration}


def _box_art(tmp_path):
    return _accepted(tmp_path, box=_BOX, cells=(48, 48), ratios=(2,))


def test_a_centre_header_one_cell_short_refuses_naming_the_shortfall(tmp_path):
    with pytest.raises(GeoclawError) as caught:
        check_topofile(_box_art(tmp_path), _header("centre", 50, xll=-12.5))

    assert caught.value.error_code == "GEOCLAW_TOPO_COVERAGE"
    text = str(caught.value)
    assert "short by 0.5 deg (1 cell of topofile 1's own 0.5 deg)" in text
    assert "topofile 1 spans x -12.5..12," in text and "x -12.5..12.5" in text


def test_a_centre_header_within_half_a_cell_covers_the_box(tmp_path):
    check_topofile(_box_art(tmp_path), _header("centre", 50, xll=-12.25))


def test_the_same_numbers_under_a_corner_header_cover_the_box(tmp_path):
    check_topofile(_box_art(tmp_path), _header("corner", 51, xll=-12.75))
    check_topofile(_box_art(tmp_path), _header("centre", 51, xll=-12.5))
    check_topofile(_box_art(tmp_path), _header("corner", 50, xll=-12.5))


def test_a_corner_header_short_of_the_box_refuses(tmp_path):
    with pytest.raises(GeoclawError) as caught:
        check_topofile(_box_art(tmp_path), _header("corner", 48))

    assert caught.value.error_code == "GEOCLAW_TOPO_COVERAGE"
    assert "corner registration" in str(caught.value)


def test_a_sliver_inside_the_old_percent_tolerance_still_refuses(tmp_path):
    sliver = _header("centre", 250, xll=-12.38, cellsize=0.1)

    with pytest.raises(GeoclawError) as caught:
        check_topofile(_box_art(tmp_path), sliver)

    assert caught.value.error_code == "GEOCLAW_TOPO_COVERAGE"
    assert "short by 0.12 deg (1.2 cells of topofile 1's own 0.1 deg)" in str(caught.value)


def test_a_coarse_file_covering_to_its_own_half_cell_passes_beside_a_fine_one(tmp_path):
    coarse = _header("centre", 26, xll=-12.0, cellsize=1.0)
    fine = _header("centre", 20, xll=-4.75, cellsize=0.5)
    check_topofiles(_box_art(tmp_path), [coarse, fine])


def test_a_flagregion_above_the_levels_refuses_by_name(tmp_path):
    over = dict(_COAST, maxlevel=4)

    with pytest.raises(MeshToolError) as caught:
        _accepted(tmp_path, mesh_op("flagregion", **over))

    assert caught.value.error_code == "MESH_FLAGREGION_LEVELS"
    assert "'coast'" in str(caught.value) and "maxlevel 4" in str(caught.value)


def test_a_grid_keyword_stated_beside_the_recipe_refuses_by_name(tmp_path):
    with pytest.raises(GeoclawError) as caught:
        grid_keywords(_accepted(tmp_path), stated=["CLAW_NUM_CELLS", "CLAW_TFINAL"])

    assert caught.value.error_code == "GEOCLAW_GRID_KEYWORD_STATED"
    assert "CLAW_NUM_CELLS" in str(caught.value)
    assert "CLAW_TFINAL" not in str(caught.value)


def test_a_recipe_without_ratios_refuses_rather_than_defaulting(tmp_path):
    with pytest.raises(MeshToolError) as caught:
        MeshSession(tool.build_mesh(mesher="claw_grid", extent=_CHILE_BOX,
                                    build={"num_cells": _CHILE_CELLS}),
                    workdir=tmp_path).accept()

    assert caught.value.error_code == "MESH_RATIOS_UNSTATED"


def test_a_recipe_without_cell_counts_refuses_rather_than_taking_clawpacks_unit_square_default(tmp_path):
    with pytest.raises(MeshToolError) as caught:
        MeshSession(tool.build_mesh(mesher="claw_grid", extent=_CHILE_BOX,
                                    build={"refinement_ratios": [2, 6]}),
                    workdir=tmp_path).accept()

    assert caught.value.error_code == "MESH_NUM_CELLS_UNSTATED" and "num_cells" in str(caught.value)


@pytest.mark.parametrize("counts", [[30], [30, 0], [30.5, 30], [True, 30], "30x30"])
def test_cell_counts_that_are_not_two_whole_numbers_refuse(tmp_path, counts):
    with pytest.raises(MeshToolError) as caught:
        MeshSession(tool.build_mesh(mesher="claw_grid", extent=_CHILE_BOX,
                                    build={"num_cells": counts, "refinement_ratios": [2]}),
                    workdir=tmp_path).accept()

    assert caught.value.error_code == "MESH_NUM_CELLS_INVALID"


def test_the_level_one_grid_is_the_stated_counts_over_the_extent(tmp_path):
    facts = _accepted(tmp_path, cells=(20, 10)).probes["claw_grid"]

    assert facts["num_cells"] == [20, 10] and facts["lower"] == [-120.0, -60.0] and facts["upper"] == [-60.0, 0.0]
    assert facts["level1_cell_deg"] == [3.0, 6.0]


def _source_region(**over):
    return mesh_op("flagregion", **{**_COAST, "t2": 10.0, **over})


def test_a_region_that_follows_the_rupture_ends_with_it_and_never_before_its_own_window(tmp_path):
    art = _accepted(tmp_path, _source_region(with_rupture=True))

    late = grid_keywords(art, rupture_end=115.4)["FLAGREGION_FLAGREGIONS"][0][4]
    early = grid_keywords(art, rupture_end=0.0)["FLAGREGION_FLAGREGIONS"][0][4]
    none = grid_keywords(art)["FLAGREGION_FLAGREGIONS"][0][4]

    assert (late, early, none) == (115.4, 10.0, 10.0)


def test_a_region_that_states_its_window_without_following_keeps_it(tmp_path):
    art = _accepted(tmp_path, _source_region())

    assert grid_keywords(art, rupture_end=115.4)["FLAGREGION_FLAGREGIONS"][0][4] == 10.0


_DIAGONAL = dict(ixy=1, method=1, s=[-110.0, -70.0], lower=[-50.0, -20.0], upper=[-30.0, 0.0], filename="RuledRectangle_Diagonal.data")


def _ruled_op(**over):
    return mesh_op("flagregion", name="diag", minlevel=2, maxlevel=3, t1=0.0, t2=1e9, ruled={**_DIAGONAL, **over})


def test_a_ruled_flagregion_lands_writes_with_clawpacks_file_and_reads_back(tmp_path):
    from clawpack.amrclaw.region_tools import RuledRectangle

    from trid3nt.engines.geoclaw.authoring.staged_check import check_staged_run

    record = grid_keywords(_accepted(tmp_path, _ruled_op()))["FLAGREGION_FLAGREGIONS"]
    assert record == [["diag", 2, 3, 0.0, 1e9, 2, {"ixy": 1, "method": 1, "s": [-110.0, -70.0], "lower": [-50.0, -20.0],
                                                   "upper": [-30.0, 0.0], "filename": "RuledRectangle_Diagonal.data"}]]
    rundir = tmp_path / "run"
    sheet = fill(GEO, CLAW_NUM_OUTPUT_TIMES=2, CLAW_TFINAL=3600.0, FLAGREGION_FLAGREGIONS=record)
    written = serialize(sheet, rundir)["written"]

    assert "'RuledRectangle_Diagonal.data' =: spatial_region_file" in (rundir / "flagregions.data").read_text()
    assert RuledRectangle(str(rundir / "RuledRectangle_Diagonal.data")).upper.tolist() == [-30.0, 0.0]
    assert "FLAGREGION_FLAGREGIONS" in check_staged_run(rundir, sheet=sheet, written=written)["checked"]


def test_a_ruled_flagregion_is_counted_by_its_polygon_not_its_bounding_box(tmp_path):
    ruled = _accepted(tmp_path, _ruled_op())
    boxed = _accepted(tmp_path, mesh_op("flagregion", name="diag", minlevel=2, maxlevel=3, t1=0.0, t2=1e9,
                                        extent=(-110.0, -50.0, -70.0, 0.0)))
    got = ruled.probes["claw_grid"]["cells_per_level"][1]["allowed"]
    bound = boxed.probes["claw_grid"]["cells_per_level"][1]["allowed"]

    assert 0 < got < bound
    assert got == pytest.approx(bound * 0.4, rel=0.05)


@pytest.mark.parametrize("over", [{"s": [-70.0, -110.0]}, {"lower": [-30.0, 1.0]}, {"ixy": 3}, {"method": 2}, {"filename": "a/b"}])
def test_a_wrong_ruled_rectangle_refuses_by_name(tmp_path, over):
    with pytest.raises(MeshToolError) as caught:
        _accepted(tmp_path, _ruled_op(**over))

    assert caught.value.error_code == "MESH_FLAGREGION_RULED"


def test_a_flagregion_states_exactly_one_of_extent_and_ruled(tmp_path):
    with pytest.raises(MeshToolError) as caught:
        _accepted(tmp_path, mesh_op("flagregion", **_COAST, ruled=_DIAGONAL))

    assert caught.value.error_code == "MESH_FLAGREGION_EXTENT"


def test_a_run_states_its_own_flagregions_in_the_engines_record_shape_and_they_replace_the_recipes(tmp_path):
    from trid3nt.engines.geoclaw.workflow import _stated_regions

    ruled = {"ixy": 1, "s": [-80.0, -70.0], "lower": [-40.0, -35.0], "upper": [-30.0, -25.0], "method": 1,
             "filename": "RuledRectangle_coast.data"}
    stated = [["coast", 2, 3, 0.0, 10000.0, 1, [-77.0, -67.0, -40.0, -30.0]],
              ["ruled", 1, 2, 0.0, 5.0, 2, ruled]]
    keywords = {"FLAGREGION_FLAGREGIONS": stated, "CLAW_TFINAL": 60.0}
    ops = _stated_regions(keywords, GEO)

    assert keywords == {"CLAW_TFINAL": 60.0}
    assert _stated_regions({"CLAW_TFINAL": 60.0}, GEO) is None
    replaced = grid_keywords(_accepted(tmp_path, *(mesh_op("flagregion", **op["kwargs"]) for op in ops)))
    assert replaced["FLAGREGION_FLAGREGIONS"][0] == stated[0]
    assert replaced["FLAGREGION_FLAGREGIONS"][1][:6] == stated[1][:6]
    assert replaced["FLAGREGION_FLAGREGIONS"][1][6]["s"] == ruled["s"]


@pytest.mark.parametrize("records", [
    "coast",
    [["coast", 2, 3, 0.0, 10.0, 1, [-77.0, -67.0, -40.0]]],
    [["coast", 2, 3, 0.0, 10.0, 3, [-77.0, -67.0, -40.0, -30.0]]],
    [["coast", 2, 3, 0.0, 10.0, 2, "RuledRectangle_coast.data"]]])
def test_a_flagregion_record_the_engine_cannot_hold_refuses_by_name(records):
    from trid3nt.engines.geoclaw.workflow import _stated_regions

    with pytest.raises(GeoclawError) as caught:
        _stated_regions({"FLAGREGION_FLAGREGIONS": records}, GEO)
    assert caught.value.error_code == "GEOCLAW_FLAGREGION_RECORD"


def test_the_refusal_names_the_short_file_and_its_own_cell_not_the_finest():
    # SYNTHETIC: a 0.5 degree file one cell short of the box, and a 0.01 degree inset file nearer the corner.
    box = ([0.0, 0.0], [10.0, 10.0])
    coarse = {"xll": 0.0, "yll": 0.0, "cellsize": 0.5, "ncols": 20, "nrows": 21, "registration": "centre"}
    inset = {"xll": 9.0, "yll": 9.0, "cellsize": 0.01, "ncols": 100, "nrows": 100, "registration": "centre"}

    with pytest.raises(GeoclawError) as caught:
        covered_by(*box, [coarse, inset])

    text = str(caught.value)
    assert "short by 0.5 deg (1 cell of topofile 1's own 0.5 deg)" in text
    assert "0.01 deg)" not in text.split("Fetch")[0].split("short by")[1].split("topofile 1 spans")[0]
