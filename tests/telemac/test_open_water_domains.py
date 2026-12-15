"""The rule a structure face is cut under, and the one number that cuts it.

Measured on a live acceptance arm that would not solve: a lone solid node inside
the designated liquid stretch stopped ARTEMIS in FRONT2.
"""

from __future__ import annotations

import numpy as np
import pytest


# -- the structure: ONE number ------------------------------------------------ #


@pytest.mark.parametrize("polygon", [False, True])
def test_land_attached_structure_retains_reflection_nodes(polygon):
    from pyproj import Transformer
    from shapely.geometry import LineString, box, mapping
    from shapely.ops import transform

    from trid3nt.engines.telemac.authoring.walked_boundary import (
        _nodes_near, _segments_utm, _settled_walk, _structure_lines)
    from trid3nt.engines.telemac.modules.artemis import stamp_boundary_rows
    from trid3nt.inputs.shape import shape

    # Synthetic verification: subtract a land-attached footprint from water.
    water = box(500000, 4000000, 500100, 4000100)
    centre = LineString([(500050, 4000000), (500050, 4000060)])
    footprint = centre.buffer(5, cap_style="flat")
    boundary = water.difference(footprint).exterior
    points = np.asarray(boundary.coords[:-1])
    back = Transformer.from_crs(32618, 4326, always_xy=True).transform
    structure = transform(back, footprint if polygon else centre)
    lines, rings = _structure_lines(shape(mapping(structure)))
    segments = _segments_utm(lines + rings, 32618)
    tolerance = 1 if polygon else 6
    near = set(_nodes_near(segments, points, list(range(len(points))), tolerance))
    solid, _ = _settled_walk(list(range(len(points))), near, set())
    assert len(solid) >= 2
    cli = "\n".join(f"0 0 0 {i + 1} {i + 1}" for i in range(len(points)))
    result = stamp_boundary_rows(cli, open_nodes=[], structure_nodes=solid,
                                 height_m=1, reflection_coef=0.5)
    assert sum(float(row.split()[6]) == 0.5 for row in result.splitlines()) == len(solid)


@pytest.mark.parametrize("attached", [False, True])
def test_om2d_build_keeps_cut_structure_on_boundary(tmp_path, attached):
    import json
    from pyproj import Transformer
    from shapely.geometry import LineString, box, mapping
    from shapely.ops import transform

    from trid3nt.engines.telemac.authoring.walked_boundary import _nodes_near, _segments_utm, _settled_walk
    from trid3nt.engines.telemac.modules.artemis import stamp_boundary_rows
    from trid3nt.inputs.domain import difference, domain
    from trid3nt.inputs.shape import shape
    from trid3nt.inputs.structure import buffer
    from trid3nt.mesh.meshers.om2d_build import op_build
    from trid3nt.mesh.shared.nodes import boundary_contours

    back = Transformer.from_crs(32618, 4326, always_xy=True).transform
    forward = Transformer.from_crs(4326, 32618, always_xy=True).transform
    water = transform(back, box(500000, 4000000, 500800, 4000800))
    start = 4000000 if attached else 4000200
    line = transform(back, LineString([(500400, start), (500400, 4000500)]))
    cut = buffer(mapping(line), width_m=100)
    water = difference(domain(mapping(water)), cut)
    path = tmp_path / "domain.geojson"
    path.write_text(json.dumps(water.geometry))
    config = {"bbox": water.bbox, "domain_geojson": str(path), "min_edge_length_m": 40,
              "max_edge_length_m": 120, "max_iter": 40, "seed": 0,
              "pre_ops": [{"fn": "feature_sizing_function", "kwargs": {}},
                          {"fn": "set_rim_size", "kwargs": {}},
                          {"fn": "enforce_mesh_gradation", "kwargs": {"gradation": 0.2}}],
              "post_ops": [{"fn": name, "kwargs": {}} for name in (
                  "delete_boundary_faces", "delete_faces_connected_to_one_face",
                  "make_mesh_boundaries_traversable")]}
    points, cells, _, _ = op_build(config)
    walked = [int(node) for ring in boundary_contours(cells) for node in ring]
    metric = np.column_stack(forward(points[:, 0], points[:, 1]))
    from trid3nt.engines.telemac.authoring.walked_boundary import _structure_lines
    lines, _ = _structure_lines(shape(mapping(line)))
    segments = _segments_utm(lines, 32618)
    near = set(_nodes_near(segments, metric, walked, 90))
    solid, _ = _settled_walk(walked, near, set())
    assert len(solid) >= 2
    assert len(boundary_contours(cells)) >= (1 if attached else 2)
    cli = "\n".join(f"0 0 0 {node + 1} {rank}" for rank, node in enumerate(walked, 1))
    stamped = stamp_boundary_rows(cli, open_nodes=[], structure_nodes=solid, height_m=1, reflection_coef=0.5)
    assert sum(float(row.split()[6]) == 0.5 for row in stamped.splitlines()) == len(solid)


def test_a_boundary_node_is_on_the_structure_when_it_stands_on_the_punched_outline():
    """The water inside the footprint was removed, so a boundary node is on the cut when
    it stands at the half-width, to the precision a relaxation places a node on a
    locked outline. An equality at exactly 10.000 m would halve one population."""
    from trid3nt.engines.telemac.authoring.walked_boundary import _nodes_near

    # one 200 m centreline segment, cut 20 m wide on a 5 m mesh: the outline runs
    # at 10 m and a node sits on it to within an edge.
    band = 20.0 / 2.0 + 5.0
    segments = [[0.0, 0.0, 200.0, 0.0]]
    points = np.array([[100.0, 10.4],     # on the outline, an edge's slack out
                       [100.0, -9.6],     # on it, the other face
                       [100.0, 40.0],     # open water well off the cut
                       [400.0, 0.0]])     # past the end of the structure
    assert _nodes_near(segments, points, [0, 1, 2, 3], band) == [0, 1]
    assert _nodes_near(segments, points, [0, 1, 2, 3], 10.0) == [1]


def test_a_lone_node_between_two_of_another_kind_is_not_a_face():
    """front2.f refuses "a solid point between two liquid points" and the reverse
    by name, so the walk settles them: a role is a RUN, and a single node whose
    two neighbours agree with each other is theirs."""
    from trid3nt.engines.telemac.authoring.walked_boundary import _settled_walk

    walk = [10, 11, 12, 13, 14, 15, 16, 17]
    structure, liquid = _settled_walk(
        walk, structure={10, 11, 13, 14}, liquid={12, 15, 16, 17})
    assert structure == [10, 11, 12, 13, 14]      # the hole at 12 closes
    assert liquid == [15, 16, 17]
    # and a lone structure node inside a liquid run goes the other way.
    structure, liquid = _settled_walk(
        walk, structure={13}, liquid={10, 11, 12, 14, 15, 16, 17})
    assert structure == []


def test_the_thermocline_is_stated_below_the_water_top_not_the_datum():
    """The hook has only the node's elevation, so a free surface the run opened
    above the datum has to enter the depth the thermocline is placed at."""
    from trid3nt.engines.telemac.modules.telemac3d import _condi_thermocline

    assert "DPTH=0.2910D0-Z(I3)" in _condi_thermocline(
        8.0, 18.0, 6.0, 1.5, 0.291)
