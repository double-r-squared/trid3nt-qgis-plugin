"""The FloPy meshers: ``triangle``, ``voronoi`` and ``gridgen``, one facade.

Three registrations and nothing else: op rosters, constructor build params and
the config the build is handed. This file composes the ask in the domain's own
UTM metres, runs ``flopy_build`` over it, and reads back the one neutral mesh - so a
triangle mesh is equally a TELEMAC mesh and a quadtree one is a DISV waiting
for its layers."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Mapping

from trid3nt.mesh.inputs import check_size, op_geometry, op_input
from trid3nt.mesh.meshers import (
    POST,
    PRE,
    BoundOp,
    Mesh,
    MeshToolError,
    OpNamespace,
    bind_ops,
    register_mesher,
    require_build,
)
from trid3nt.mesh.meshers.flopy_build import build_arrays

__all__ = ["GRIDGEN", "TRIANGLE", "VORONOI", "build"]

#: The error code and sentence for each Gridgen base-grid parameter the library has no default for.
_GRIDGEN_REQUIRED = {key: ("MESH_EDGE_UNSTATED", f"StructuredGrid's {key}: the cell widths along the {axis}, in metres")
                     for key, axis in (("delr", "columns"), ("delc", "rows"))}

#: Triangle's own methods, VERBATIM, all pre-build: they write the .poly file
#: the executable reads. The DOMAIN rings are config, not an op - the extent is
#: the recipe's own param - so a declared add_polygon adds a component beside it.
_TRIANGLE_OPS = ("add_polygon", "add_hole", "add_region")
#: Gridgen's own methods, VERBATIM, all pre-build: they write the .dfn inputs
#: the executable reads. With none, the base rectilinear grid IS the mesh.
_GRIDGEN_OPS = ("add_active_domain", "add_refinement_features")

#: The one refine word all three meshers answer to, under the name the driver defines it by: finer inside a
#: polygon layer. The driver expands it into the library's own calls.
_REGION_OPS = ("set_region_size",)

#: The constructors' own keyword arguments, declared like an op roster.
_TRIANGLE_BUILD = ("maximum_area", "angle", "nodes", "additional_args")
_GRIDGEN_BUILD = ("delr", "delc", "xoff", "yoff", "angrot")


def build(recipe: Any) -> Mesh:
    """Cut this recipe's domain with Triangle, its Voronoi dual, or Gridgen."""
    from trid3nt.mesh.meshers import get_mesher

    mesher = get_mesher(recipe.mesher)
    ops = bind_ops(mesher, recipe.ops)
    outer, holes, source, bbox = _domain(recipe.extent, mesher.name)
    require_build(mesher, recipe.build)
    rings_m, epsg = _project(outer + holes)
    outer_m, holes_m = rings_m[:len(outer)], rings_m[len(outer):]
    bounds_m = _bounds(rings_m)

    with tempfile.TemporaryDirectory(prefix="mesh-") as scratch:
        rundir = Path(scratch)
        config: dict[str, Any] = {
            "mesher": mesher.name,
            "outer_rings": outer_m,
            "holes": holes_m,
            "crs_epsg": epsg,
            "domain_source": source,
            "ops": [_staged(op, rundir, index, epsg)
                    for index, op in enumerate(ops) if op.phase == PRE],
        }
        if mesher.name in ("triangle", "voronoi"):
            config.update({key: recipe.build[key] for key in _TRIANGLE_BUILD if key in recipe.build})
            if "maximum_area" in config:
                config["maximum_area"] = _checked_area(config["maximum_area"], bbox)
        else:
            config.update(_gridgen_base(recipe.build, bounds_m))
        try:
            points, cells, stats = build_arrays(config, str(rundir))
        except MeshToolError:
            raise
        except Exception as exc:
            raise MeshToolError(
                "MESH_BUILD_FAILED",
                f"the flopy_grid mesher build failed: {type(exc).__name__}: {exc}") from exc

    mesh = _read_built(points, cells, stats, epsg, source, ops=ops,
                       base_lines=(len(config["delr"]) + len(config["delc"])
                                   if mesher.name == "gridgen" else 0))
    for op in ops:
        if op.phase == POST:
            mesh = op.fn(mesh, **{name: op_input(value)
                                  for name, value in op.kwargs.items()})
    return mesh


def _checked_area(stated: Any, bbox: tuple[float, float, float, float]) -> float:
    """Triangle's ``maximum_area`` in square metres, refused where the mesh it asks for is past the node or solve limits.

    The limits are held to the equilateral triangle of that area, whose edge is sqrt(4 area / sqrt(3))."""
    import math

    area = float(stated)
    check_size(math.sqrt(4.0 * area / math.sqrt(3.0)) if area > 0.0 else area, bbox,
               name="maximum_area", stated=f"a maximum_area of {area:g} m2")
    return area


def _gridgen_base(build: Mapping[str, Any],
                  bounds: tuple[float, float, float, float]) -> dict[str, Any]:
    """The base StructuredGrid's words, stated under ``build``: a width is one number for every cell of its axis
    or one per cell. Cell counts are derived here - one home, never in the driver."""
    minx, miny, maxx, maxy = bounds
    delr, delc = build["delr"], build["delc"]
    ncol = (len(delr) if isinstance(delr, (list, tuple))
            else max(1, int(round((maxx - minx) / float(delr)))))
    nrow = (len(delc) if isinstance(delc, (list, tuple))
            else max(1, int(round((maxy - miny) / float(delc)))))
    return {
        "delr": ([float(delr)] * ncol if isinstance(delr, (int, float))
                 else [float(v) for v in delr]),
        "delc": ([float(delc)] * nrow if isinstance(delc, (int, float))
                 else [float(v) for v in delc]),
        "xoff": float(build.get("xoff", minx)),
        "yoff": float(build.get("yoff", miny)),
        "angrot": float(build.get("angrot", 0.0)),
        "sources": {"xoff": "stated" if "xoff" in build else "extent",
                    "yoff": "stated" if "yoff" in build else "extent"},
    }


def _domain(extent: Any, mesher: str
            ) -> tuple[list, list, str, tuple[float, float, float, float]]:
    """The recipe's extent as ``(outer rings, holes, source, lonlat bbox)``.

    A BOX is a domain here: a rectangular aquifer is a rectangle, and the
    structured examples arrive as one."""
    if extent is None:
        raise MeshToolError(
            "MESH_EXTENT_MISSING",
            f"mesher {mesher!r} cuts its domain from the recipe's extent and "
            "this recipe declares none; give it the closed outline the "
            "equations are solved over (a polygon, or a rectangular box).")
    if (isinstance(extent, (tuple, list)) and len(extent) == 4
            and all(isinstance(v, (int, float)) for v in extent)):
        west, south, east, north = (float(v) for v in extent)
        ring = [[west, south], [east, south], [east, north], [west, north]]
        return [ring], [], (f"extent box ({west:g}, {south:g}, {east:g}, "
                            f"{north:g})"), _lonlat_bbox([ring])

    polygons = _polygons(op_geometry(extent))
    if not polygons:
        raise MeshToolError(
            "MESH_DOMAIN_NOT_A_POLYGON",
            f"the extent {extent!r} carries no polygon, so there is no "
            "interior to mesh. Give it the closed outline the equations are "
            "solved over - drawn, the user's own layer, or one a producer "
            "measured.")
    from shapely.geometry import shape as _shape

    outers: list[list[list[float]]] = []
    holes: list[list[list[float]]] = []
    for document in polygons:
        geometry = _shape(document)
        parts = geometry.geoms if geometry.geom_type == "MultiPolygon" \
            else [geometry]
        for part in parts:
            outers.append([[float(x), float(y)]
                           for x, y in part.exterior.coords])
            holes.extend([[float(x), float(y)]
                          for interior in part.interiors
                          for x, y in interior.coords])
    bbox = _lonlat_bbox(outers + holes)
    return outers, holes, f"domain polygon ({len(outers)} part(s))", bbox


def _polygons(document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Every polygon geometry a supplied domain document carries."""
    out: list[Mapping[str, Any]] = []

    def walk(geometry: Any) -> None:
        if not isinstance(geometry, Mapping):
            return
        kind = str(geometry.get("type") or "")
        if kind in ("Polygon", "MultiPolygon"):
            out.append(dict(geometry))
        elif kind == "GeometryCollection":
            for part in geometry.get("geoms") or geometry.get("geometries") or ():
                walk(part)

    features = document.get("features") if isinstance(document, Mapping) else None
    if features is not None:
        for feature in features:
            walk((feature or {}).get("geometry"))
    else:
        walk(document.get("geometry") if "geometry" in document else document)
    return out


def _lonlat_bbox(rings: list[list[list[float]]]) -> tuple[float, float,
                                                           float, float]:
    """The box the rings occupy, checked to BE lon/lat."""
    xs = [x for ring in rings for x, _y in ring]
    ys = [y for ring in rings for _x, y in ring]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    # Planar metres staged as a domain would be projected a second time and
    # land millions of cells away, failing as an allocation error rather than
    # as the CRS mismatch it is.
    if not (-180.0 <= bbox[0] <= 180.0 and -180.0 <= bbox[2] <= 180.0
            and -90.0 <= bbox[1] <= 90.0 and -90.0 <= bbox[3] <= 90.0):
        raise MeshToolError(
            "MESH_DOMAIN_NOT_LONLAT",
            f"the extent spans {bbox}, which is outside the lon/lat range this "
            "mesher works in - it is projected coordinates, most likely metres. "
            "Reproject the domain to EPSG:4326 before handing it over.")
    return bbox


def _bounds(rings: list[list[list[float]]]) -> tuple[float, float, float, float]:
    """The box the rings occupy, in whatever units they are already in."""
    xs = [x for ring in rings for x, _y in ring]
    ys = [y for ring in rings for _x, y in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def _project(rings: list[list[list[float]]]) -> tuple[list, int]:
    """The rings in the domain's own UTM zone -> ``(rings_m, epsg)``.

    Triangle and Gridgen are planar and know no CRS, so the whole build - the
    domain, every staged geometry, the returned nodes - is one projection."""
    from trid3nt.mesh.shared.nodes import reproject_nodes_to_utm

    import numpy as np

    flat = np.array([point for ring in rings for point in ring], dtype=float)
    projected, epsg = reproject_nodes_to_utm(flat)
    out, cursor = [], 0
    for ring in rings:
        out.append([[float(x), float(y)]
                    for x, y in projected[cursor:cursor + len(ring)]])
        cursor += len(ring)
    return out, int(epsg)


def _staged(op: BoundOp, rundir: Path, index: int, epsg: int) -> dict[str, Any]:
    """One op as the container reads it: its name and its kwargs, geometry
    projected into the mesh's own zone and staged under /data.

    Code-as-data: the name travels verbatim and the driver calls it verbatim.
    A non-geometry value - a layer list, a level, an attribute - passes through."""
    kwargs: dict[str, Any] = {}
    for name, value in op.kwargs.items():
        converted = op_input(value)
        if _is_geojson(converted):
            projected = _project_geojson(converted, epsg)
            local = rundir / f"op{index}_{name}.geojson"
            local.write_text(json.dumps(projected))
            kwargs[name] = str(local)
        else:
            kwargs[name] = converted
    return {"fn": op.name, "kwargs": kwargs}


def _is_geojson(value: Any) -> bool:
    if isinstance(value, Mapping):
        return "type" in value
    return isinstance(value, list) and bool(value) and all(
        isinstance(entry, Mapping) and "type" in entry for entry in value)


def _project_geojson(value: Any, epsg: int) -> Any:
    """Any position pair inside the document, through the mesh's projection."""
    from pyproj import Transformer

    transform = Transformer.from_crs(4326, epsg, always_xy=True)

    def walk(node: Any) -> Any:
        if isinstance(node, Mapping):
            return {key: walk(part) for key, part in node.items()
                    if key != "bbox"}
        if isinstance(node, (list, tuple)):
            if node and isinstance(node[0], (int, float)):
                x, y = transform.transform(float(node[0]), float(node[1]))
                return [x, y, *[float(v) for v in node[2:]]]
            return [walk(part) for part in node]
        return node

    return walk(value)


def _merge_twins(points: Any, cells: Any, lines: int) -> tuple[Any, Any, int]:
    """``(points, cells, merged)`` with every vertex gridgen wrote twice at one position made one.

    A gridgen vertex is a sum of up to ``lines`` widths from the origin, so the two writings of one corner
    differ by the rounding of those sums: at most ``lines`` spacings of the largest coordinate on each axis.
    Vertices that close are one corner (a cell that would collapse onto fewer than three corners refuses)."""
    import numpy as np
    from scipy.spatial import cKDTree

    tolerance = float(np.sqrt(2.0) * lines * np.spacing(np.abs(points).max()))
    leader = np.arange(points.shape[0])
    for a, b in sorted(cKDTree(points).query_pairs(tolerance)):
        while leader[a] != a:
            a = leader[a]
        while leader[b] != b:
            b = leader[b]
        leader[max(a, b)] = min(a, b)
    for node in range(leader.size):
        leader[node] = leader[leader[node]]
    merged = int(np.count_nonzero(leader != np.arange(leader.size)))
    if not merged:
        return points, cells, 0
    walks = [leader[np.asarray(row, dtype=np.int64)] for row in cells]
    for number, walk in enumerate(walks):
        if len(set(walk.tolist())) < len(walk):
            raise MeshToolError(
                "MESH_GRIDGEN_VERTICES_COLLAPSE",
                f"gridgen wrote cell {number} with corners closer than {tolerance:.3g} m, the rounding of its "
                "own coordinates, so merging its duplicated vertices would leave it fewer than its corners; "
                "state a base width with fewer digits (a round number of metres)")
    kept = np.unique(leader)
    renumber = np.full(points.shape[0], -1, dtype=np.int64)
    renumber[kept] = np.arange(kept.size)
    walks = [renumber[walk] for walk in walks]
    cells = np.asarray(walks, dtype=np.int64) if isinstance(cells, np.ndarray) else walks
    return points[kept], cells, merged


def _read_built(points: Any, cells: Any, stats: Mapping[str, Any], epsg: int,
                source: str, ops: tuple[BoundOp, ...], base_lines: int = 0) -> Mesh:
    """The build's arrays as the neutral mesh, in the zone they were built."""
    import numpy as np

    merged = 0
    if base_lines:
        points, cells, merged = _merge_twins(points, cells, base_lines)
    from pyproj import Transformer

    # The acceptance places a mesh on the map by its lon/lat extent, which a mesh built in UTM states itself.
    lon, lat = Transformer.from_crs(epsg, 4326, always_xy=True).transform(
        points[:, 0], points[:, 1])
    return Mesh(
        points=points, cells=cells, crs_authid=f"EPSG:{epsg}", bed=None,
        meta={
            "utm_epsg": epsg,
            "lonlat_bbox": (float(np.min(lon)), float(np.min(lat)),
                            float(np.max(lon)), float(np.max(lat))),
            "domain_source": source,
            "probes": dict(stats.get("probes") or {}),
            "artifact": {
                "provenance": {
                    "mesher_library": stats.get("library"),
                    "mesher": stats.get("mesher"),
                    "crs": f"EPSG:{epsg}",
                    "domain_source": source,
                    **({"maximum_area_m2": stats["maximum_area"]}
                       if "maximum_area" in stats else {}),
                    **({"build_sources": stats["sources"]}
                       if "sources" in stats else {}),
                    "op_notes": [op.note for op in ops if op.note]
                    + ([f"{merged} vertices gridgen wrote twice at one corner were merged"] if merged else []),
                },
            },
            "synthetic_inputs": [
                {"param": "mesh_domain",
                 "value": f"{points.shape[0]} nodes / "
                          f"{stats.get('element_count', 0)} elements",
                 "basis": "derived",
                 "real_source_if_any": source},
            ],
        })


def _triangle_cell_m(build: Mapping[str, Any], _bbox: Any) -> float | None:
    """The side of a square of Triangle's ``maximum_area``, in metres; ``None`` where the library's own no-limit default stands."""
    area = build.get("maximum_area")
    return None if area is None else float(area) ** 0.5


def _gridgen_cell_m(build: Mapping[str, Any], _bbox: Any) -> float | None:
    """The widest base cell width ``delr`` or ``delc`` states, in metres."""
    widths = [float(w) for key in ("delr", "delc") if build.get(key) is not None
              for w in (build[key] if isinstance(build[key], (list, tuple)) else [build[key]])]
    return max(widths) if widths else None


TRIANGLE = register_mesher(
    "triangle",
    build,
    kinds=("unstructured_tri",),
    namespaces=(OpNamespace(origin="triangle", phase="lattice",
                            names=_TRIANGLE_OPS),
                OpNamespace(origin="flopy_grid", phase="lattice",
                            names=_REGION_OPS)),
    default_ops=(),
    build_params=_TRIANGLE_BUILD,
    cell_m=_triangle_cell_m,
)

VORONOI = register_mesher(
    "voronoi",
    build,
    kinds=("voronoi",),
    # Voronoi polygons are the DUAL of the same Triangle build, so they take
    # Triangle's ops verbatim and its constructor's params beside them.
    namespaces=(OpNamespace(origin="triangle", phase="lattice",
                            names=_TRIANGLE_OPS),
                OpNamespace(origin="flopy_grid", phase="lattice",
                            names=_REGION_OPS)),
    default_ops=(),
    build_params=_TRIANGLE_BUILD,
    cell_m=_triangle_cell_m,
)

GRIDGEN = register_mesher(
    "gridgen",
    build,
    kinds=("quadtree",),
    namespaces=(OpNamespace(origin="gridgen", phase="lattice",
                            names=_GRIDGEN_OPS),
                OpNamespace(origin="flopy_grid", phase="lattice",
                            names=_REGION_OPS)),
    # No default ops: with no refinement the base rectilinear grid IS the mesh,
    # which is how a structured example reaches DISV through this one path.
    default_ops=(),
    build_params=_GRIDGEN_BUILD,
    required_build=_GRIDGEN_REQUIRED,
    cell_m=_gridgen_cell_m,
)
