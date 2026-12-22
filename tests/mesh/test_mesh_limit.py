"""A mesh whose estimated node count passes MESH_MAX_NODES refuses before it builds, in AUTO and user-gated alike."""

from __future__ import annotations

import mesh_builds
import pytest

from trid3nt import settings
from trid3nt.mesh.meshers import MeshToolError
from trid3nt.mesh.session import MeshSession
from trid3nt.mesh.tool import tool

_AOI = (-83.50, 35.00, -83.40, 35.09)


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf"), True])
@pytest.mark.parametrize("name,unit", [("h0", "m"), ("maximum_area", "m2")])
def test_mesh_parameters_reject_nonpositive_and_nonfinite_values(value, name, unit):
    from trid3nt import help
    from trid3nt.errors import GateRefusedError
    from trid3nt.mesh.recipe import H0, MAXIMUM_AREA, MIN_EDGE

    parameter = {"h0": H0, "maximum_area": MAXIMUM_AREA}[name]
    with pytest.raises(GateRefusedError, match=f"greater than 0 {unit}") as caught:
        parameter.accept(value)
    assert f"greater than 0 {unit}" in caught.value.hint
    assert f"greater than 0 {unit}" in parameter.doc_line
    for asked in ("h0", "min_edge_length", "maximum_area"):
        assert help(asked)["exclusive_minimum"] == MIN_EDGE.minimum


def test_the_removed_resolution_parameter_has_no_help_and_no_input():
    from trid3nt.mesh import recipe

    assert not hasattr(recipe, "RESOLUTION")
    assert "mesh_resolution_m" not in {row.name for row in recipe.INPUTS}


@pytest.mark.asyncio
async def test_om2d_plan_refuses_missing_h0():
    from types import SimpleNamespace
    from trid3nt.errors import GateRefusedError
    from trid3nt.runtime.workflow import Workflow

    recipe = tool.build_mesh(mesher="om2d", extent={}, ops=[])
    with pytest.raises(GateRefusedError, match="h0") as caught:
        await Workflow._recipe(None, SimpleNamespace(run={}, data={}), recipe, set())
    assert "h0" in caught.value.hint


@pytest.mark.asyncio
async def test_a_build_name_the_run_leaves_unstated_leaves_the_library_default_standing():
    from types import SimpleNamespace
    from trid3nt.runtime.workflow import Workflow

    recipe = tool.build_mesh(mesher="triangle", extent={}, build={"maximum_area": "maximum_area"})
    left = await Workflow._recipe(None, SimpleNamespace(run={"maximum_area": None}, data={}), recipe, set())
    assert left["build"] == {}
    stated = await Workflow._recipe(None, SimpleNamespace(run={"maximum_area": 2500}, data={}), recipe, set())
    assert stated["build"] == {"maximum_area": 2500.0}


@pytest.mark.asyncio
async def test_a_build_name_the_run_states_out_of_range_refuses_by_name():
    from types import SimpleNamespace
    from trid3nt.errors import GateRefusedError
    from trid3nt.runtime.workflow import Workflow

    recipe = tool.build_mesh(mesher="triangle", extent={}, build={"maximum_area": "maximum_area"})
    with pytest.raises(GateRefusedError, match="maximum_area.*valid range"):
        await Workflow._recipe(None, SimpleNamespace(run={"maximum_area": -4.0}, data={}), recipe, set())


@pytest.mark.asyncio
async def test_a_grid_whose_library_has_no_cell_counts_refuses_when_the_run_states_none():
    from types import SimpleNamespace
    from trid3nt.errors import GateRefusedError
    from trid3nt.runtime.workflow import Workflow

    recipe = tool.build_mesh(mesher="claw_grid", extent={}, build={"num_cells": "num_cells", "refinement_ratios": [2]})
    with pytest.raises(GateRefusedError, match="claw_grid requires num_cells") as caught:
        await Workflow._recipe(None, SimpleNamespace(run={"num_cells": None}, data={}), recipe, set())
    assert "num_cells" in caught.value.hint
    stated = await Workflow._recipe(None, SimpleNamespace(run={"num_cells": [38, 30]}, data={}), recipe, set())
    assert stated["build"] == {"num_cells": [38, 30], "refinement_ratios": [2]}


@pytest.mark.asyncio
async def test_recipe_refuses_invalid_operation_edge_before_build():
    from types import SimpleNamespace
    from trid3nt.errors import GateRefusedError
    from trid3nt.mesh.tool import mesh_op
    from trid3nt.runtime.workflow import Workflow

    recipe = tool.build_mesh(mesher="om2d", extent={}, build={"h0": 40},
                             ops=[mesh_op("feature_sizing_function", min_edge_length=0)])
    with pytest.raises(GateRefusedError, match="min_edge_length.*greater than 0 m"):
        await Workflow._recipe(None, SimpleNamespace(run={}, data={}), recipe, set())


@pytest.mark.asyncio
async def test_case_edge_is_refused_by_fill_with_range(tmp_path):
    from trid3nt import case
    from trid3nt.assist.source import Source
    from trid3nt.mesh.recipe import H0
    from trid3nt.runtime.fill import Fill, _answer

    c = case(tmp_path)
    path = tmp_path / "case.py"
    path.write_text(f"from trid3nt import case\nc = case({str(tmp_path)!r})\n"
                    "m = c.model('artemis_harbor_agitation')\nm.h0 = 0\n")
    source = Source(path, path.read_bytes(), path.read_bytes())
    model = source.model()
    assert model._stated["h0"] == 0
    assert "greater than 0 m" in model.help("h0")
    state = Fill(model._workflow)
    await _answer(state, "h0", H0, 0)
    assert state.inputs["h0"].state == "rejected"
    assert "greater than 0 m" in state.inputs["h0"].reason


def _session(tmp_path, resolution_m=400.0) -> MeshSession:
    return MeshSession(tool.build_mesh(
        mesher="reg_grid", kind="structured_grid", extent=_AOI,
        build={"resolution_m": resolution_m}), workdir=tmp_path)


@pytest.mark.parametrize("auto", [True, False])
def test_over_the_limit_refuses_by_name_in_either_mode(tmp_path, auto):
    token = settings.bind_run({"AUTO": auto, "MESH_MAX_NODES": 100})
    try:
        with pytest.raises(MeshToolError) as caught:
            _session(tmp_path).mesh
    finally:
        settings.reset_run(token)
    text = str(caught.value)
    assert caught.value.error_code == "MESH_TOO_LARGE"
    assert "resolution_m" in text and "MESH_MAX_NODES" in text
    assert "100" in text and "estimated" in text


@pytest.mark.parametrize("auto", [True, False])
def test_under_the_limit_builds(tmp_path, auto):
    token = settings.bind_run({"AUTO": auto, "MESH_MAX_NODES": 1_000_000})
    try:
        assert _session(tmp_path).mesh.node_count > 100
    finally:
        settings.reset_run(token)


def test_raising_the_setting_lets_the_same_ask_through(tmp_path):
    token = settings.bind_run({"MESH_MAX_NODES": 100})
    try:
        with pytest.raises(MeshToolError):
            _session(tmp_path).mesh
    finally:
        settings.reset_run(token)
    token = settings.bind_run({"MESH_MAX_NODES": 10_000_000})
    try:
        assert _session(tmp_path / "again").mesh.node_count > 100
    finally:
        settings.reset_run(token)


def test_the_default_caps_no_mesh_size():
    """MESH_MAX_NODES is OFF by default: a stated edge far finer than any budget is taken as stated, not refused."""
    from trid3nt.mesh.inputs import check_size

    assert check_size(0.5, (-122.68, 45.51, -122.66, 45.52), name="h0") == 0.5


def _bed_session(tmp_path, cell_deg, **build):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    from trid3nt.mesh.tool import mesh_op

    tif = tmp_path / "bed.tif"
    with rasterio.open(tif, "w", driver="GTiff", height=200, width=200, count=1,
                       dtype="float32", crs="EPSG:4326",
                       transform=from_origin(-80.01, 26.01, cell_deg, cell_deg)) as dst:
        dst.write(np.full((1, 200, 200), -5.0, dtype="float32"))
    return MeshSession(tool.build_mesh(
        mesher="reg_grid", kind="structured_grid",
        extent=(-80.0, 25.99, -79.99, 26.0),
        ops=[mesh_op("set_bed", source=str(tif))], build=build or None), workdir=tmp_path / "w")


def _built(session, limit):
    token = settings.bind_run({"MESH_MAX_NODES": limit})
    try:
        return session.mesh
    finally:
        settings.reset_run(token)


def _edge_m(mesh) -> float:
    return mesh.meta["dlat"] * mesh.meta["m_per_deg_lat"]


def test_an_unstated_edge_is_not_taken_from_the_bed_or_the_limit(tmp_path):
    """The lattice constructor has no default and a data raster's cell is not a value for it."""
    with pytest.raises(MeshToolError) as caught:
        _built(_bed_session(tmp_path, 1 / 3600), 10_000_000)
    assert caught.value.error_code == "MESH_EDGE_UNSTATED" and "resolution_m" in str(caught.value)


def test_a_stated_edge_is_used_as_stated_under_the_limit(tmp_path):
    mesh = _built(_bed_session(tmp_path, 1 / 3600, resolution_m=100.0), 400)
    assert _edge_m(mesh) == pytest.approx(100.0, rel=0.1)


def test_a_stated_edge_over_the_limit_refuses(tmp_path):
    with pytest.raises(MeshToolError, match="MESH_MAX_NODES"):
        _built(_bed_session(tmp_path, 1 / 3600, resolution_m=5.0), 400)


def _solve_built(session, *, budget, limit=10_000_000):
    session.solve_estimate = mesh_builds.a_second_per_node
    token = settings.bind_run({"MESH_MAX_NODES": limit, "SOLVE_BUDGET_S": budget})
    try:
        return session.mesh
    finally:
        settings.reset_run(token)


@pytest.mark.parametrize("auto", [True, False])
def test_a_stated_edge_over_the_solve_budget_refuses_by_name(tmp_path, auto):
    session = _bed_session(tmp_path, 1 / 3600, resolution_m=5.0)
    token = settings.bind_run({"AUTO": auto})
    try:
        with pytest.raises(MeshToolError) as caught:
            _solve_built(session, budget=400)
    finally:
        settings.reset_run(token)
    text = str(caught.value)
    assert caught.value.error_code == "SOLVE_OVER_BUDGET"
    assert "SOLVE_BUDGET_S" in text and "resolution_m" in text and "400" in text


def test_a_stated_edge_under_the_solve_budget_stands(tmp_path):
    mesh = _solve_built(_bed_session(tmp_path, 1 / 3600, resolution_m=100.0), budget=400)
    assert _edge_m(mesh) == pytest.approx(100.0, rel=0.1)


def test_with_the_budget_unset_nothing_is_refused(tmp_path):
    mesh = _solve_built(_bed_session(tmp_path, 1 / 3600, resolution_m=5.0), budget=0)
    assert _edge_m(mesh) == pytest.approx(5.0, rel=0.1)


def test_the_budget_is_off_by_default(tmp_path):
    from trid3nt.settings import setting

    assert setting("SOLVE_BUDGET_S") == 0


def test_an_engine_with_no_estimate_is_not_held_to_the_budget(tmp_path):
    token = settings.bind_run({"SOLVE_BUDGET_S": 1})
    try:
        mesh = _bed_session(tmp_path, 1 / 3600, resolution_m=5.0).mesh
    finally:
        settings.reset_run(token)
    assert _edge_m(mesh) == pytest.approx(5.0, rel=0.1)


@pytest.mark.parametrize("template,name,default", [
    ("modflow_water_table", "maximum_area", 6000.0), ("modflow_plume", "maximum_area", 6000.0),
    ("modflow_pumping_drawdown", "maximum_area", 6000.0), ("modflow_streamflow_depletion", "maximum_area", 6000.0),
    ("geoclaw_storm_surge", "num_cells", None), ("geoclaw_tsunami_inundation", "num_cells", None)])
def test_templates_expose_the_mesh_parameter_and_its_declared_default(template, name, default):
    from trid3nt import templates

    row = templates.get(template).fn.workflow.input(name)
    assert row.name == name and row.default == default and row.stated_only


def test_no_template_or_workflow_still_names_the_removed_resolution_inputs():
    from trid3nt import templates

    for template in ("modflow_water_table", "geoclaw_storm_surge", "geoclaw_tsunami_inundation", "telemac_dye_release"):
        names = {row.name for row in templates.get(template).fn.workflow.inputs}
        assert not names & {"mesh_resolution_m", "level1_cell_m"}
