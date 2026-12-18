"""The regular-grid mesher: a geographic extent plus a cell edge -> the lattice.

The node lattice and its quad cells - the geometry a structured deck writes as
an origin plus cell counts. No library namespace of its own; the shared
primitives ride along, so a lattice that wants a bed says ``set_bed``. Its one
constructor parameter is the one its own code takes, ``resolution_m``, the cell
edge in metres along a meridian: nothing states a value for it, so an unstated
one refuses."""

from __future__ import annotations

from typing import Any

import numpy as np

from trid3nt.mesh.grid_geometry import (
    RegularGrid, regular_grid_from_bbox,
)
from trid3nt.mesh.meshers import (
    Mesh,
    MeshToolError,
    register_mesher,
    require_build,
)

__all__ = ["REG_GRID", "build", "lattice"]


def build(recipe: Any) -> Mesh:
    """Build the lattice this recipe's extent and ``resolution_m`` describe."""
    extent = recipe.extent
    if not isinstance(extent, (tuple, list)):
        # A lattice IS its origin, cell size and counts; dropping cells outside a polygon would make it indescribable,
        # so narrowing is refused and escalates to the mesher that meshes an interior.
        raise MeshToolError(
            "MESH_POLYGON_DOMAIN_UNSUPPORTED",
            "mesher 'reg_grid' takes a rectangular extent: a regular lattice is "
            "an origin plus cell counts, and masking it to a polygon leaves a "
            "geometry a structured deck cannot write. Mesh the polygon interior "
            "with mesher='om2d', or pass the polygon's bounding box.",
            escalation={"tool": "build_mesh",
                        "overrides": {"mesher": "om2d", "extent": extent}})
    from trid3nt.mesh.inputs import check_size

    require_build(REG_GRID, recipe.build)
    box = tuple(float(v) for v in extent)
    edge = check_size(float(recipe.build["resolution_m"]), box, name="resolution_m")
    return _with_ops(lattice(regular_grid_from_bbox(box, edge)), recipe)


def _with_ops(mesh: Mesh, recipe: Any) -> Mesh:
    """Run the recipe's ops over the lattice, in their declared order.

    Every op a reg_grid recipe can name is a shared primitive running here."""
    from trid3nt.mesh.inputs import op_input
    from trid3nt.mesh.meshers import bind_ops

    for op in bind_ops(REG_GRID, recipe.ops):
        mesh = op.fn(mesh, **{name: op_input(value)
                              for name, value in op.kwargs.items()})
    return mesh


def lattice(grid: RegularGrid) -> Mesh:
    """The node lattice and its counter-clockwise quad cells over ``grid``, in lon/lat."""
    lons = grid.min_lon + np.arange(grid.ncol + 1, dtype=float) * grid.dlon
    lats = grid.min_lat + np.arange(grid.nrow + 1, dtype=float) * grid.dlat
    xx, yy = np.meshgrid(lons, lats)
    points = np.column_stack([xx.ravel(), yy.ravel()])
    stride = grid.ncol + 1
    rows, cols = np.meshgrid(np.arange(grid.nrow), np.arange(grid.ncol),
                             indexing="ij")
    sw = (rows * stride + cols).ravel().astype(np.int64)
    # counter-clockwise from the south-west corner
    cells = np.column_stack([sw, sw + 1, sw + stride + 1, sw + stride])
    return Mesh(
        # A regular grid carries no bed of its own: elevations arrive from a
        # sampled raster, and a zero-filled bed would read to a solver as ground
        # at sea level.
        points=points, cells=cells, crs_authid="EPSG:4326", bed=None,
        meta={"extent": (grid.min_lon, grid.min_lat, grid.max_lon, grid.max_lat),
              "ncol": grid.ncol, "nrow": grid.nrow,
              "dlon": grid.dlon, "dlat": grid.dlat,
              "m_per_deg_lon": grid.m_per_deg_lon,
              "m_per_deg_lat": grid.m_per_deg_lat})


REG_GRID = register_mesher(
    "reg_grid",
    build,
    kinds=("structured_grid",),
    # No default ops: a lattice at the stated cell edge is the whole of what an
    # undeclared ask asked for, and a bed it did not name is a bed it does not
    # have.
    default_ops=(),
    build_params=("resolution_m",),
    required_build={"resolution_m": ("MESH_EDGE_UNSTATED", "the cell edge in metres along a meridian")},
    cell_m=lambda build, _bbox: float(build["resolution_m"]) if build.get("resolution_m") is not None else None,
)
