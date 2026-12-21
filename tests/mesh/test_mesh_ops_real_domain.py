"""Every searchable om2d op, built through the real om2d build over a real harbour.

Point Judith Harbor, RI: the OpenStreetMap water polygon and the NOAA BlueTopo bed (tests/mesh/point_judith/).
The coast mesh template is the baseline; each case pipes one op on and builds. The library is the optional mesh extra."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("oceanmesh")

from trid3nt import case
from trid3nt.inputs.structure import buffer
from trid3nt.mesh.meshers import MeshToolError, om2d

_DATA = Path(__file__).parent / "point_judith"
_BED = str(_DATA / "bed_16m.tif")
_DOMAIN = json.loads((_DATA / "water_domain.geojson").read_text())["geometry"]
_FINEST_M = 30.0
_BREAKWATER = [[-71.50831, 41.35412], [-71.50726, 41.35414], [-71.49785, 41.35975]]
_SOUTH_EDGE = {"type": "LineString", "coordinates": [[-71.525, 41.338], [-71.492, 41.338]]}

#: op -> (the pipe's keywords, the sentence the build states when that op ran, or None)
_CASES = {
    "bathymetric_gradient_sizing_function": (dict(dem=_BED, slope_parameter=5.0, filter_quotient=50), "bathymetric_gradient_sizing_function"),
    "distance_sizing_from_line_function": (dict(line_file={"type": "LineString", "coordinates": _BREAKWATER}, min_edge_length=_FINEST_M, rate=0.15), "distance_sizing_from_line_function"),
    "distance_sizing_from_point_function": (dict(point_file={"type": "Point", "coordinates": _BREAKWATER[1]}, min_edge_length=_FINEST_M, rate=0.15), "distance_sizing_from_point_function"),
    "distance_sizing_function": (dict(rate=0.15), "distance_sizing_function"),
    "enforce_mesh_size_bounds_elevation": (dict(dem=_BED, bounds=[[60.0, 120.0, -19.0, -10.0]]), "enforce_mesh_size_bounds_elevation"),
    "feature_sizing_function": (dict(r=10.0), "feature_sizing_function"),
    "wavelength_sizing_function": (dict(dem=_BED, wl=3, period=8.0), "wavelength_sizing_function"),
    "enforce_mesh_gradation": (dict(gradation=0.35), "enforce_mesh_gradation"),
    "delete_boundary_faces": (dict(min_qual=0.15), None),
    "delete_exterior_faces": (dict(min_disconnected_area=0.2), None),
    "delete_faces_connected_to_one_face": (dict(max_iter=1), None),
    "delete_interior_faces": ({}, None),
    "fix_mesh": (dict(delete_unused=False), None),
    "laplacian2": ({}, None),
    "make_mesh_boundaries_traversable": (dict(min_disconnected_area=0.2), None),
    "mesh_clean": ({}, None),
    "identify_ocean_boundary_sections": (dict(depth_threshold=-8.0), None),
    "set_region_size": (dict(geometry=buffer(_BREAKWATER, width_m=300.0), edge_length_m=15.0), "region(edge_length=15m)"),
    "set_rim_size": (dict(edge_length_m=60.0), "rim(edge_length=60m"),
    "set_bed": (dict(source=_BED, interp="nearest"), None),
    "set_boundary_roles": (dict(open=_SOUTH_EDGE), None),
}


def _coast(tmp_path):
    chain = case(tmp_path).mesh("coast")
    ops = []
    for op in chain.recipe.ops:
        kwargs = dict(op.kwargs)
        if op.fn == "set_bed":
            kwargs["source"] = _BED
        elif op.fn == "identify_ocean_boundary_sections":
            kwargs["depth_threshold"] = -12.0
        elif op.fn == "enforce_mesh_gradation":
            kwargs["gradation"] = 0.2
        ops.append(type(op)(op.fn, kwargs))
    return replace(chain, recipe=replace(chain.recipe, ops=tuple(ops)))


def _build(chain):
    return om2d.build(replace(chain.recipe, extent=_DOMAIN, build={"h0": _FINEST_M}))


def test_generation_and_polygon_check_use_the_sizing_field(tmp_path, monkeypatch):
    import numpy as np
    from trid3nt.mesh.meshers import om2d_build as driver

    original_generate = driver.om.generate_mesh
    original_check = driver._dropped_polygons
    seen = {}

    def generate(*args, **kwargs):
        assert "min_edge_length" not in kwargs
        assert "max_iter" not in kwargs
        return original_generate(*args, **kwargs)

    def check(path, points, cells, edge):
        triangles = points[cells]
        actual = min(np.linalg.norm(triangles[:, i] - triangles[:, (i + 1) % 3], axis=1).min()
                     for i in range(3))
        seen["edge"] = edge
        assert edge == pytest.approx(actual)
        return original_check(path, points, cells, edge)

    monkeypatch.setattr(driver.om, "generate_mesh", generate)
    monkeypatch.setattr(driver, "_dropped_polygons", check)
    _build(_coast(tmp_path))
    assert seen["edge"] > 0


@pytest.mark.parametrize("op", sorted(_CASES))
def test_the_op_builds_over_the_real_domain(tmp_path, op):
    kwargs, stated = _CASES[op]
    mesh = _build(_coast(tmp_path).pipe(op, **kwargs))
    assert mesh.element_count > 0
    if stated:
        assert stated in mesh.meta["artifact"]["provenance"]["sizing_source"]
    if op == "set_bed":
        assert mesh.has_bed
    if op == "set_boundary_roles":
        assert mesh.meta["boundary_roles"]["open"]
    if op == "identify_ocean_boundary_sections":
        assert "identify_ocean_boundary_sections" in mesh.meta["op_results"]


def test_compute_minimum_combines_two_declared_sizing_fields(tmp_path):
    chain = _coast(tmp_path).pipe("distance_sizing_function", rate=0.15).pipe("compute_minimum")
    mesh = _build(chain)
    assert "compute_minimum" in mesh.meta["artifact"]["provenance"]["sizing_source"]


def test_multiscale_sizing_refuses_with_a_hint_before_anything_is_built(tmp_path):
    chain = _coast(tmp_path).pipe("multiscale_sizing_function")
    with pytest.raises(MeshToolError) as refused:
        _build(chain)
    assert refused.value.error_code == "MESH_OP_NEEDS_INPUT"
    assert "list_of_grids" in str(refused.value) and "set_region_size" in str(refused.value)


def test_a_clean_op_lands_before_the_attach_ops_so_the_bed_is_painted_on_the_final_nodes(tmp_path):
    names = [op.fn for op in _coast(tmp_path).pipe("laplacian2").recipe.ops]
    assert names.index("laplacian2") < names.index("set_bed")
    assert names.index("fix_mesh") < names.index("laplacian2")
    assert [op.fn for op in _coast(tmp_path).pipe("set_boundary_roles", open=_SOUTH_EDGE).recipe.ops][-1] == "set_boundary_roles"


def test_fixed_source_is_an_interior_vertex_alongside_the_locked_rim(tmp_path):
    import numpy as np
    from trid3nt.mesh.shared.nodes import interior_nodes

    source = [-71.50, 41.35]
    recipe = replace(_coast(tmp_path).recipe, extent=_DOMAIN, build={"h0": _FINEST_M, "pfix": [source]})
    mesh = om2d.build(recipe)
    distance = np.linalg.norm(mesh.meta["lonlat"] - source, axis=1)
    assert distance.min() < 1e-9
    assert interior_nodes(mesh.cells, mesh.node_count)[distance.argmin()]
    assert mesh.meta["probes"]["constrained_points"] > 1
    with pytest.raises(MeshToolError) as refused:
        om2d.build(replace(recipe, build={"h0": _FINEST_M, "pfix": [[0, 0]]}))
    assert refused.value.error_code == "MESH_PFIX_INVALID"
