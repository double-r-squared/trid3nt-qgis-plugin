"""The ``om2d`` mesher: OceanMesh2D, wrapped where it lives.

Three registrations and nothing else: op namespaces, the role adapter, the
default recipe. The library is the optional ``mesh`` extra; this file composes
the ask, runs ``om2d_build`` over it, and reads back the one neutral mesh."""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from trid3nt.inputs.geometry import METRES_PER_DEGREE
from trid3nt.mesh.inputs import finest_edge, op_geometry
from trid3nt.mesh.meshers import (
    POST,
    PRE,
    BoundOp,
    Mesh,
    MeshToolError,
    OpNamespace,
    bind_ops,
    mesh_op,
    register_mesher,
)

logger = logging.getLogger("trid3nt.mesh.meshers.om2d")

__all__ = ["OM2D", "build"]

#: DistMesh seeds its initial point cloud from numpy's global generator, which
#: ``generate_mesh`` seeds itself from this value: one number is the whole
#: difference between a replayable recipe and a mesh that drifts per rebuild.
_SEED = 0

#: Metres per degree of latitude, for the extent's own span.

#: How far an apex may sit off its longest side, as a fraction of that side, before the three nodes are ONE LINE: no area to invert,
#: and the boundary walk counts it as a second rim (the "pinched" domain a solver refuses). Relative, so a graded mesh's finest
#: elements are not judged against its coarsest.
_COLLAPSED_HEIGHT_FRAC = 1e-3

#: How close two nodes may sit before a single-precision geometry file writes them
#: as one point, in metres. A UTM northing spends its mantissa on seven digits,
#: which leaves a fraction of a metre.
_COINCIDENT_TOLERANCE_M = 1.0

#: How far a boundary vertex may sit off the box the domain was cut from and still
#: count as ON it, in metres. The cut draws that edge exactly, so this covers only
#: what the coordinates themselves round away.
_ON_BOX_TOLERANCE_M = 1.0

#: The oceanmesh functions an op may name, by phase. A roster, not introspection: the library is installed only in the GPL-isolated image.
#: Kwargs bind in the container against the real signature and the library's own error surfaces verbatim.
_OCEANMESH_SIZING = (
    "bathymetric_gradient_sizing_function",
    "compute_minimum",
    "distance_sizing_from_line_function",
    "distance_sizing_from_point_function",
    "distance_sizing_function",
    "enforce_mesh_size_bounds_elevation",
    "feature_sizing_function",
    "multiscale_sizing_function",
    "wavelength_sizing_function",
)
_OCEANMESH_ON_A_MESH = (
    "delete_boundary_faces",
    "delete_exterior_faces",
    "delete_faces_connected_to_one_face",
    "delete_interior_faces",
    "fix_mesh",
    "laplacian2",
    "make_mesh_boundaries_traversable",
    "mesh_clean",
)

#: om2d's own pre-generation primitives, under their driver ``def`` names. Each imposes state on the domain the library has no single
#: word for: locking an outline in, sizing inside a drawn polygon, sizing the extent's own rim.
_OM2D_PRIMITIVES = ("set_region_size", "set_rim_size")

#: The ops an undeclared ask gets: the rim at the size word, then the library's clean passes. It sizes no interior. The rim is the exception:
#: no library sizing function measures the extent's outline, so the open boundary would run far past the size word. A declared recipe replaces this list wholesale.
#: No bed: the bed slot's ingestion decides the source; a recipe hands the merged surface to ``set_bed`` and an undeclared ask is unbedded.
#: No smoothing pass: ``laplacian2`` can fold elements beside a locked rim, each still counter-clockwise, so signed-area checks miss it
#: and the boundary walk meets the unpaired edges as extra rims.
_DEFAULT_OPS = (
    mesh_op("set_rim_size"),
    mesh_op("delete_boundary_faces"),
    mesh_op("delete_faces_connected_to_one_face"),
    mesh_op("make_mesh_boundaries_traversable"),
    mesh_op("fix_mesh"),
)


def build(recipe: Any) -> Mesh:
    """Mesh the water side of the shoreline, or the interior of a supplied polygon."""
    with tempfile.TemporaryDirectory(prefix="mesh-") as scratch:
        return _build(recipe, Path(scratch))


#: Ops whose required input is a library object no recipe can state, with the refusal's hint.
_NEEDS_LIBRARY_OBJECT = {
    "multiscale_sizing_function": (
        "list_of_grids",
        "it blends a hierarchy of nested sizing grids ordered coarsest to finest, and a recipe states no grid; "
        "size a finer area inside the domain with set_region_size or distance_sizing_from_line_function, "
        "and combine fields with compute_minimum"),
}


def _build(recipe: Any, rundir: Path) -> Mesh:
    ops = bind_ops(OM2D, recipe.ops)
    for op in ops:
        needed = _NEEDS_LIBRARY_OBJECT.get(op.name)
        if needed and needed[0] not in op.kwargs:
            raise MeshToolError(
                "MESH_OP_NEEDS_INPUT",
                f"{op.name!r} needs {needed[0]!r} and a recipe cannot supply it: {needed[1]}.")
    notes: list[str] = []
    domain = _domain(recipe.extent, rundir)
    if recipe.build.get("h0") in (None, ""):
        raise MeshToolError("MESH_H0_REQUIRED", "OceanMesh Shoreline requires h0 in metres; state build={'h0': ...} for this domain.")
    h0, edge_note = finest_edge(recipe.build["h0"], (), domain.bbox, domain.area_m2, name="h0")
    notes.extend([edge_note] if edge_note else [])

    pre = [op for op in ops if op.phase == PRE]
    post = [op for op in ops if op.phase == POST]
    # Everything before the first of OUR primitives runs in the same container
    # call as the generation: the library's clean passes renumber the nodes, and a
    # bed painted on the host cannot survive a renumbering it never saw.
    split = next((i for i, op in enumerate(post)
                  if op.origin == "primitives"), len(post))
    config = {
        "bbox": list(domain.bbox),
        "domain_geojson": str(rundir / domain.polygon_name),
        "open_runs_geojson": (None if domain.open_runs_name is None
                              else str(rundir / domain.open_runs_name)),
        "h0": h0,
        "max_edge_length_m": _unbounded_m(domain.bbox),
        "seed": _SEED,
        "pre_ops": [_staged(op, rundir, index, h0, notes)
                    for index, op in enumerate(pre)],
        "post_ops": [_staged(op, rundir, len(pre) + i, h0, notes)
                     for i, op in enumerate(post[:split])],
    }
    points, cells, pfix, stats = _generate(config)

    mesh, stats = _read_built(points, cells, pfix, stats, domain, h0, ops,
                              stated=recipe.build.get("h0") not in (None, ""))
    mesh = _apply_tail(mesh, post[split:], rundir, h0, notes)
    if any(op.origin == "oceanmesh" for op in post[split:]):
        driver = _driver()
        count = driver._dropped_polygons(
            config["domain_geojson"], mesh.meta["lonlat"], mesh.cells,
            driver._smallest_edge(mesh.meta["lonlat"], mesh.cells))
        mesh = dataclasses.replace(mesh, meta={**dict(mesh.meta),
            "probes": {**dict(mesh.meta.get("probes") or {}), "dropped_polygons": count}})
    mesh = _emitted(mesh, rundir, domain, stats, notes)
    return (dataclasses.replace(mesh, meta={**dict(mesh.meta),
                                            "edge_notes": [edge_note]})
            if edge_note else mesh)


def _unbounded_m(bbox: tuple[float, float, float, float]) -> float:
    """The extent's own diagonal, in metres: no edge inside it can be longer, so
    a coarsest edge here bounds nothing - the library's own default."""
    lon0, lat0, lon1, lat1 = (float(v) for v in bbox)
    across = (lon1 - lon0) * METRES_PER_DEGREE * math.cos(math.radians(0.5 * (lat0 + lat1)))
    return round(math.hypot(across, (lat1 - lat0) * METRES_PER_DEGREE), 1)


def _read_built(points: Any, cells: Any, pfix: Any, stats: Mapping[str, Any],
                domain: "_Domain", h0: float,
                ops: tuple[BoundOp, ...], *, stated: bool
                ) -> tuple[Mesh, Mapping[str, Any]]:
    """The build's arrays as the neutral mesh, cleaned once and projected."""
    import numpy as np

    from trid3nt.mesh.shared.nodes import reproject_nodes_to_utm

    lonlat = np.asarray(points, dtype=float)
    cells = np.asarray(cells, dtype=np.int64)
    pfix = np.asarray(pfix, dtype=float)
    lonlat, cells, repaired = _clean_once(lonlat, cells)
    points, utm_epsg = reproject_nodes_to_utm(lonlat)
    return Mesh(
        points=points, cells=cells, crs_authid=f"EPSG:{int(utm_epsg)}",
        meta={
            "utm_epsg": int(utm_epsg),
            "h0": h0,
            "lonlat": lonlat,
            "lonlat_bbox": (float(lonlat[:, 0].min()), float(lonlat[:, 1].min()),
                            float(lonlat[:, 0].max()), float(lonlat[:, 1].max())),
            "domain_source": domain.source,
            "probes": {
                **({"rim_edge_length_m": dict(stats["rim_edge_length_m"])}
                   if stats.get("rim_edge_length_m") else {}),
                **_conformal_probe(points, pfix, int(utm_epsg)),
                **({"degenerate_elements_repaired": repaired} if repaired else {}),
                **({"clean_notes": list(stats["clean_notes"])}
                   if stats.get("clean_notes") else {}),
                "dropped_polygons": int(stats.get("dropped_polygons", 0)),
            },
            "artifact": {
                "provenance": {
                    "mesher_library": stats.get("engine", "oceanmesh (unreported)"),
                    "h0": h0,
                    "max_el_m": _unbounded_m(domain.bbox),
                    "seed": _SEED,
                    "sizing_source": _sizing_source(stats, domain),
                    "domain_source": domain.source,
                    "op_notes": [op.note for op in ops if op.note],
                },
            },
            "synthetic_inputs": [
                {"param": "h0", "value": h0, "units": "m",
                 "basis": "user" if stated else "derived"},
                {"param": "mesh_domain",
                 "value": f"{points.shape[0]} nodes / {cells.shape[0]} elements",
                 "basis": "derived",
                 "real_source_if_any": _sizing_source(stats, domain)},
            ],
        }), stats


def _apply_tail(mesh: Mesh, tail: list[BoundOp], rundir: Path,
                h0: float, notes: list[str]) -> Mesh:
    """The ops declared after the first primitive, in their declared order.

    OUR primitives run here, on the host, against the real callable."""
    results = dict(mesh.meta.get("op_results") or {})
    for index, op in enumerate(tail):
        if op.origin == "primitives":
            mesh = op.fn(mesh, **_bound_inputs(op))
            continue
        before = (mesh.node_count, mesh.element_count)
        mesh, result = _run_tail_op(mesh, op, rundir, index, h0, notes)
        if (mesh.node_count, mesh.element_count) != before:
            raise MeshToolError(
                "MESH_OP_RENUMBERED_AFTER_BED",
                f"the op {op.name!r} changed this mesh from {before[0]} nodes / "
                f"{before[1]} elements to {mesh.node_count} / "
                f"{mesh.element_count} after a primitive had already painted node "
                "values onto it; declare a topology-changing op before the first "
                "set_ op in the recipe.")
        results[op.name] = result
    return dataclasses.replace(mesh, meta={**dict(mesh.meta),
                                           "op_results": results})


def _run_tail_op(mesh: Mesh, op: BoundOp, rundir: Path, index: int,
                 h0: float, notes: list[str]) -> tuple[Mesh, Any]:
    """One library op over the mesh as it now stands -> the mesh and its result."""
    import numpy as np

    lonlat = np.asarray(mesh.meta["lonlat"], dtype=float)
    driver = _driver()
    try:
        new_lonlat, new_cells, report = driver.op_post(
            {"h0": h0,
             "max_edge_length_m": _unbounded_m(mesh.meta["lonlat_bbox"]),
             "ops": [_staged(op, rundir, index, h0, notes)]},
            lonlat, np.asarray(mesh.cells, dtype=np.int64),
            np.asarray(mesh.bed, dtype=float) if mesh.has_bed else None)
    except MeshToolError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise MeshToolError(
            "MESH_BUILD_FAILED",
            f"the om2d mesher post failed: {type(exc).__name__}: {exc}") from exc
    report = json.loads(json.dumps(report))
    new_lonlat = np.asarray(new_lonlat, dtype=float)
    if new_lonlat.shape == lonlat.shape and np.allclose(new_lonlat, lonlat):
        return mesh, report["results"].get(op.name)
    from trid3nt.mesh.shared.nodes import reproject_nodes_to_utm

    points, utm_epsg = reproject_nodes_to_utm(new_lonlat)
    return dataclasses.replace(
        mesh, points=points, cells=np.asarray(new_cells, dtype=np.int64),
        crs_authid=f"EPSG:{int(utm_epsg)}",
        meta={**dict(mesh.meta), "lonlat": new_lonlat,
              "utm_epsg": int(utm_epsg)}), report["results"].get(op.name)


def _bound_inputs(op: BoundOp) -> dict[str, Any]:
    """One primitive's kwargs with every data value converted, once."""
    from trid3nt.mesh.inputs import op_input

    return {name: op_input(value) for name, value in op.kwargs.items()}


def _staged(op: BoundOp, rundir: Path, index: int, h0: float,
            notes: list[str]) -> dict[str, Any]:
    """One op as the build reads it: its name and its kwargs with data staged as files in the rundir.

    Code-as-data: the name travels verbatim and the driver calls it verbatim."""
    from trid3nt.mesh.inputs import op_input

    kwargs: dict[str, Any] = {}
    for name, value in op.kwargs.items():
        converted = op_input(value)
        if isinstance(converted, Path):
            local = rundir / f"op{index}_{name}{converted.suffix or '.tif'}"
            local.write_bytes(converted.read_bytes())
            kwargs[name] = str(local)
        elif isinstance(converted, Mapping) and "type" in converted:
            local = rundir / f"op{index}_{name}.geojson"
            minimum = op.kwargs.get("min_edge_length")
            staged = (_resampleable_lines(converted, float(minimum), op.name, notes)
                      if op.name == "distance_sizing_from_line_function" and minimum is not None
                      else converted)
            local.write_text(json.dumps(staged))
            kwargs[name] = str(local)
        else:
            kwargs[name] = converted
    return {"fn": op.name, "kwargs": kwargs}


def _resampleable_lines(doc: Mapping[str, Any], h0: float,
                        op_name: str, notes: list[str]) -> Mapping[str, Any]:
    """A staged LINE layer with the lines one declared edge cannot walk removed.

    Only line geometries are measured; a polygon passes through untouched."""
    entries = _geojson_geometries(doc)
    if not any(_is_line(geometry) for _holder, geometry in entries):
        return doc

    from pyproj import Geod

    geod = Geod(ellps="WGS84")
    features: list[dict[str, Any]] = []
    total = dropped = 0
    for holder, geometry in entries:
        if _is_line(geometry):
            walks = _line_parts(geometry)
            # A sizing function walks each line at the min edge; a line shorter than one edge makes the library die in a resample.
            # Length is geodesic (WGS84) per PART: a multi-line of short parts crashes the same walk.
            kept = [walk for walk in walks
                    if _walk_length_m(geod, walk) >= h0]
            total += len(walks)
            dropped += len(walks) - len(kept)
            if not kept:
                continue
            geometry = ({"type": "LineString", "coordinates": kept[0]}
                        if len(kept) == 1
                        else {"type": "MultiLineString", "coordinates": kept})
        features.append({
            "type": "Feature", "geometry": dict(geometry),
            "properties": dict((holder or {}).get("properties") or {})})
    if not dropped:
        return doc
    if dropped == total:
        raise MeshToolError(
            "MESH_SIZING_LINES_BELOW_RESOLUTION",
            f"every one of the {total} lines handed to {op_name!r} measures "
            f"shorter than the declared {h0:g} m edge, so there is "
            "nothing this op can size: a line shorter than one edge cannot be "
            "walked at that edge. Declare a finer min_edge_length, or supply lines "
            "longer than one edge.")
    notes.append(
        f"{op_name}: {dropped} of {total} lines measured shorter than the "
        f"declared {h0:g} m edge, were below sizing resolution and "
        "were not used")
    return {"type": "FeatureCollection", "features": features}


def _geojson_geometries(doc: Mapping[str, Any]
                        ) -> list[tuple[Mapping[str, Any] | None, Mapping[str, Any]]]:
    """Every geometry of a GeoJSON document, each with the feature carrying it."""
    kind = str(doc.get("type") or "")
    if kind == "FeatureCollection":
        return [(feature, (feature or {}).get("geometry") or {})
                for feature in doc.get("features") or ()]
    if kind == "Feature":
        return [(doc, doc.get("geometry") or {})]
    return [(None, doc)]


def _is_line(geometry: Mapping[str, Any]) -> bool:
    return str(geometry.get("type") or "").endswith("LineString")


def _line_parts(geometry: Mapping[str, Any]) -> list[list[list[float]]]:
    """The one or many coordinate walks a line geometry carries."""
    coords = list(geometry.get("coordinates") or ())
    if str(geometry.get("type")) == "MultiLineString":
        return [list(part) for part in coords]
    return [coords]


def _walk_length_m(geod: Any, walk: list[list[float]]) -> float:
    """One coordinate walk's geodesic length in metres; a walk of one is zero."""
    if len(walk) < 2:
        return 0.0
    return float(geod.line_length([point[0] for point in walk],
                                  [point[1] for point in walk]))


@dataclass(frozen=True)
class _Domain:
    """The polygon the mesh is cut from, and the stretches of its edge the water
    crosses - which are the edge that is not shoreline."""

    #: The lon/lat box the triangulator seeds inside: the polygon's own bounds.
    bbox: tuple[float, float, float, float]
    source: str
    polygon_name: str
    open_runs_name: str | None = None
    area_m2: float | None = None


def _domain(extent: Any, rundir: Path) -> _Domain:
    """Resolve the recipe's extent into the domain the box cuts the mesh from."""
    if extent is None:
        raise MeshToolError(
            "MESH_EXTENT_MISSING",
            "mesher 'om2d' cuts its domain from a POLYGON and this recipe "
            "declares none; give it the closed outline the equations are solved "
            "over - drawn, the user's own layer, or one a producer measured.")
    box = (isinstance(extent, (tuple, list)) and len(extent) == 4
           and all(isinstance(v, (int, float)) for v in extent))
    document = {} if box else op_geometry(extent)
    polygons = _polygons(document)
    if not polygons:
        raise MeshToolError(
            "MESH_DOMAIN_NOT_A_POLYGON",
            f"the extent {extent!r} carries no polygon, so there is no interior "
            "to mesh. A BOX IS NOT A DOMAIN: the water is cut out of one before "
            "a mesh is built - a fetched coastline over the box - and the "
            "polygon that leaves is what is meshed.")
    name = "domain.geojson"
    (rundir / name).write_text(json.dumps(
        {"type": "GeometryCollection", "geometries": polygons,
         **({"mesh_cuts": document["mesh_cuts"]} if document.get("mesh_cuts") else {})}))
    source = f"domain polygon ({len(polygons)} part(s))"
    bbox = _lonlat_bounds(_geometry_bounds(polygons), source)
    return _Domain(bbox=bbox, source=source, polygon_name=name,
                   open_runs_name=_open_runs(extent, polygons, bbox, rundir),
                   area_m2=_geometry_area_m2(polygons, bbox))


def _open_runs(extent: Any, polygons: list[dict[str, Any]],
               bbox: tuple[float, ...], rundir: Path) -> str | None:
    """The faces of this domain's edge the water CROSSES, staged, or ``None``."""
    faces = _open_faces(extent, polygons, bbox)
    if not faces:
        return None
    name = "open_runs.geojson"
    (rundir / name).write_text(json.dumps({
        "type": "FeatureCollection", "features": faces}))
    return name


def _open_faces(extent: Any, polygons: list[dict[str, Any]],
                bbox: tuple[float, ...]) -> list[dict[str, Any]]:
    """Every stretch of this domain's edge that is NOT shoreline, as GeoJSON faces.

    Sizing measures the shoreline as the edge MINUS this list: declared inflow/outflow/open runs plus each boundary segment on the cut box."""
    from trid3nt.inputs.boundary import OPEN_TYPES

    declared = [{"type": "Feature", "properties": {"type": run.type},
                 "geometry": run.face}
                for run in (getattr(extent, "runs", None) or ())
                if run.type in OPEN_TYPES]
    return declared + _box_faces(polygons, bbox)


def _box_faces(polygons: list[dict[str, Any]],
               bbox: tuple[float, ...]) -> list[dict[str, Any]]:
    """The boundary segments that lie ON ``bbox``, one face each.

    The segment is the unit, never its run (a face names the shorter way round the ring). An OUTER ring on the box the whole way
    round was DRAWN as that box, so it is all shore; island holes say nothing about how the outer ring got there."""
    west, south, east, north = (float(v) for v in bbox)
    lat_tol = _ON_BOX_TOLERANCE_M / METRES_PER_DEGREE
    lon_tol = lat_tol / max(0.15, math.cos(math.radians(0.5 * (south + north))))
    sides = ((west, lon_tol, 0), (east, lon_tol, 0),
             (south, lat_tol, 1), (north, lat_tol, 1))
    faces: list[dict[str, Any]] = []
    outer_walked = outer_on_box = 0
    for ring, outer in _rings(polygons):
        for start, end in zip(ring[:-1], ring[1:]):
            on_box = any(abs(start[axis] - at) <= tol and abs(end[axis] - at) <= tol
                         for at, tol, axis in sides)
            if outer:
                outer_walked += 1
                outer_on_box += on_box
            if on_box:
                faces.append({
                    "type": "Feature", "properties": {"type": "open"},
                    "geometry": {"type": "LineString",
                                 "coordinates": [list(start), list(end)]}})
    return [] if outer_on_box == outer_walked else faces


def _rings(polygons: list[dict[str, Any]]
           ) -> list[tuple[list[tuple[float, float]], bool]]:
    """Every closed ring the domain's polygons carry, each flagged outer or hole."""
    out: list[tuple[list[tuple[float, float]], bool]] = []
    for geometry in polygons:
        coordinates = geometry.get("coordinates") or ()
        parts = ([coordinates] if str(geometry.get("type")) == "Polygon"
                 else coordinates)
        out.extend(([(float(x), float(y)) for x, y in ring], index == 0)
                   for part in parts for index, ring in enumerate(part))
    return out


def _lonlat_bounds(bbox: tuple[float, ...], source: str) -> tuple[float, ...]:
    """``bbox`` if it is lon/lat, else the refusal that names what it is instead."""
    west, south, east, north = (float(v) for v in bbox)
    # Sizing numbers are degrees converted at the domain's latitude; an extent in projected metres would read as a lattice millions of cells wide
    # and fail as an allocation error in the triangulator rather than as a CRS mismatch.
    if -180.0 <= west <= 180.0 and -180.0 <= east <= 180.0 \
            and -90.0 <= south <= 90.0 and -90.0 <= north <= 90.0:
        return (west, south, east, north)
    raise MeshToolError(
        "MESH_DOMAIN_NOT_LONLAT",
        f"the extent from the {source} spans {(west, south, east, north)}, which "
        "is outside the lon/lat range this mesher works in - it is projected "
        "coordinates, most likely metres. Reproject the domain to EPSG:4326 "
        "before handing it over.")


def _polygons(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every polygon geometry a supplied domain document carries."""
    out: list[dict[str, Any]] = []

    def walk(geometry: Any) -> None:
        if not isinstance(geometry, Mapping):
            return
        kind = str(geometry.get("type") or "")
        if kind in ("Polygon", "MultiPolygon"):
            out.append(dict(geometry))
        elif kind == "GeometryCollection":
            for part in geometry.get("geometries") or ():
                walk(part)

    features = doc.get("features") if isinstance(doc, Mapping) else None
    if features is not None:
        for feature in features:
            walk((feature or {}).get("geometry"))
    else:
        walk(doc.get("geometry") if "geometry" in doc else doc)
    return out


def _geometry_bounds(geometries: list[dict[str, Any]]
                     ) -> tuple[float, float, float, float]:
    """The lon/lat box the supplied domain occupies."""
    from shapely.geometry import shape as _shape
    from shapely.ops import unary_union

    minx, miny, maxx, maxy = unary_union([_shape(g) for g in geometries]).bounds
    return (float(minx), float(miny), float(maxx), float(maxy))


def _geometry_area_m2(geometries: list[dict[str, Any]],
                      bbox: tuple[float, float, float, float]) -> float:
    """The area of the supplied domain in square metres, at the box's mid-latitude."""
    from shapely.geometry import shape as _shape
    from shapely.ops import unary_union

    degrees = unary_union([_shape(g) for g in geometries]).area
    return float(degrees * METRES_PER_DEGREE ** 2
                 * math.cos(math.radians(0.5 * (bbox[1] + bbox[3]))))


def _driver() -> Any:
    """The ``om2d_build`` module, imported on first use, or the refusal naming the extra that installs oceanmesh."""
    import importlib
    import importlib.util

    if importlib.util.find_spec("oceanmesh") is None:
        raise MeshToolError(
            "MESH_OCEANMESH_MISSING",
            "the om2d mesher needs the oceanmesh library and it is not installed; "
            "install the mesh extra: pip install -e '.[mesh]' (it builds against "
            "libcgal-dev libgmp-dev libmpfr-dev libeigen3-dev)")
    return importlib.import_module("trid3nt.mesh.meshers.om2d_build")


#: The driver seeds numpy's process-wide generator; builds run in worker threads, so one at a time keeps a seed its own.
_BUILD_LOCK = threading.Lock()


def _generate(config: dict[str, Any]) -> tuple[Any, Any, Any, dict[str, Any]]:
    """One build -> ``(lon/lat points, cells, pfix, stats)``; the process's numpy generator is left as it was found."""
    import numpy as np

    driver = _driver()
    with _BUILD_LOCK:
        state = np.random.get_state()
        try:
            points, cells, pfix, stats = driver.op_build(config)
        except MeshToolError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise MeshToolError(
                "MESH_BUILD_FAILED",
                f"the om2d mesher build failed: {type(exc).__name__}: {exc}") from exc
        finally:
            np.random.set_state(state)
    return points, cells, pfix, json.loads(json.dumps(stats))


def _sizing_source(stats: Mapping[str, Any], domain: _Domain) -> str:
    """What ACTUALLY sized the mesh, copied from the mesher's own report."""
    active = [str(s) for s in (stats.get("sizing_functions") or [])]
    if not active:
        return f"{domain.source}; sizing functions unreported by the mesher"
    return f"{domain.source}; " + "; ".join(active)


def _clean_once(lonlat: Any, cells: Any) -> tuple[Any, Any, int]:
    """Orphan re-indexing, CCW normalization and the fusions a FILE forces.

    How many elements were dropped is reported, never absorbed."""
    from trid3nt.mesh.shared.nodes import tin_topology

    topo = tin_topology()
    depths = _zeros(lonlat)
    points, cells, depths = topo.clean_and_orient(lonlat, cells, depths)
    points, cells, depths, merged = _merge_coincident(points, cells, depths)
    keep = _has_area(points, cells)
    collapsed = int((~keep).sum())
    if collapsed or merged:
        points, cells, depths = topo.clean_and_orient(points, cells[keep],
                                                      depths)
    cells, folded = _unfolded(points, cells)
    if folded:
        points, cells, depths = topo.clean_and_orient(points, cells, depths)
    return points, cells, collapsed + merged + folded


def _zeros(points: Any) -> Any:
    import numpy as np

    return np.zeros(np.asarray(points).shape[0], dtype=float)


def _merge_coincident(points: Any, cells: Any,
                      depths: Any) -> tuple[Any, Any, Any, int]:
    """Fuse nodes closer together than the geometry file can tell apart."""
    import numpy as np
    from scipy.spatial import cKDTree

    xy = np.asarray(points, dtype=float)
    tol = _COINCIDENT_TOLERANCE_M / (METRES_PER_DEGREE * max(
        0.15, float(np.cos(np.radians(xy[:, 1].mean())))))
    pairs = cKDTree(xy).query_pairs(tol, output_type="ndarray")
    if pairs.size == 0:
        return points, cells, depths, 0
    keep_id = np.arange(xy.shape[0], dtype=np.int64)
    for high, low in np.sort(pairs, axis=1)[:, ::-1]:
        keep_id[high] = keep_id[low]
    merged = int((keep_id != np.arange(xy.shape[0])).sum())
    return points, keep_id[np.asarray(cells, dtype=np.int64)], depths, merged


def _unfolded(points: Any, cells: Any) -> tuple[Any, int]:
    """The elements, less any that COVER GROUND another already covers.

    Two counter-clockwise triangles traversing one edge in the SAME direction overlap, which signed area cannot see.
    The smaller of the pair is the fold."""
    import numpy as np

    tri = np.asarray(cells, dtype=np.int64)
    xy = np.asarray(points, dtype=float)
    a, b, c = xy[tri[:, 0]], xy[tri[:, 1]], xy[tri[:, 2]]
    area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
                  - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
    owner: dict[tuple[int, int], int] = {}
    drop: set[int] = set()
    for index, row in enumerate(tri):
        for head, tail in ((row[0], row[1]), (row[1], row[2]), (row[2], row[0])):
            edge = (int(head), int(tail))
            first = owner.get(edge)
            if first is None:
                owner[edge] = index
                continue
            loser = first if area[first] < area[index] else index
            drop.add(loser)
    if not drop:
        return cells, 0
    keep = np.ones(tri.shape[0], dtype=bool)
    keep[sorted(drop)] = False
    logger.warning("om2d: %d folded element(s) dropped - each covered ground a "
                   "neighbour already covered", len(drop))
    return tri[keep], len(drop)


def _has_area(points: Any, cells: Any) -> Any:
    """Which elements are a triangle rather than three points on one line."""
    import numpy as np

    xy = np.asarray(points, dtype=float)
    tri = np.asarray(cells, dtype=np.int64)
    a, b, c = xy[tri[:, 0]], xy[tri[:, 1]], xy[tri[:, 2]]
    twice = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
                   - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
    longest = np.maximum.reduce([np.hypot(*(b - a).T), np.hypot(*(c - b).T),
                                 np.hypot(*(a - c).T)])
    # twice / longest IS the apex's distance from that side, so the comparison is
    # the same test without the division a collapsed element makes unsafe.
    return twice > _COLLAPSED_HEIGHT_FRAC * longest ** 2


def _conformal_probe(points_m: Any, pfix: Any, utm_epsg: int) -> dict[str, Any]:
    """How far the mesh ended up from the outlines it was constrained to.

    Reported, never asserted; a build that constrained nothing reports nothing."""
    import numpy as np
    from pyproj import Transformer
    from scipy.spatial import cKDTree

    pfix = np.asarray(pfix, dtype=float)
    if pfix.size == 0:
        return {}
    tr = Transformer.from_crs(4326, int(utm_epsg), always_xy=True)
    x, y = tr.transform(pfix[:, 0], pfix[:, 1])
    distance, _ = cKDTree(np.asarray(points_m, dtype=float)).query(
        np.column_stack([x, y]), k=1)
    return {"constrained_points": int(pfix.shape[0]),
            "breakline_offset_m": {
                "max": float(distance.max()),
                "median": float(np.median(distance)),
                "measured": "distance from each constrained outline vertex to the "
                            "nearest mesh node"}}


def _emitted(mesh: Mesh, rundir: Path, domain: _Domain,
             stats: Mapping[str, Any], notes: list[str]) -> Mesh:
    """Segment the boundary ONCE and measure what the walk holds -> the mesh."""
    from trid3nt.mesh.shared.nodes import boundary_contours

    roles = {role: list(nodes) for role, nodes
             in dict(mesh.meta.get("boundary_roles") or {}).items() if nodes}
    sections = _open_sections(mesh)
    info: dict[str, Any] = {"source": domain.source}
    probes: dict[str, Any] = {
        "boundary_loops_measured": len(boundary_contours(mesh.cells))}
    runs = {role: int(count) for role, count
            in dict(mesh.meta.get("boundary_role_runs") or {}).items()}
    if sections:
        roles["open"] = [node for section in sections for node in section["nodes"]]
        runs["open"] = runs.get("open", 0) + len(sections)
        info.update({
            "open_boundary_sections": len(sections),
            "open_node_count": len(roles["open"]),
            "section_node_counts": [len(s["nodes"]) for s in sections],
            "section_rim": [s.get("rim") for s in sections],
            "section_mean_bed_m": [s["mean_bed_m"] for s in sections],
            "section_centroid": [s["centroid"] for s in sections],
            "identified_by": "oceanmesh.identify_ocean_boundary_sections",
            "designated_by": "om2d"})
        probes["open_boundary_sections"] = len(sections)
        probes["open_node_count"] = len(roles["open"])
    if roles:
        info["roles"] = {role: len(nodes) for role, nodes in roles.items()}
    if runs:
        # How many SECTIONS each role landed as, which is the number the solver's
        # own liquid-boundary numbering has to agree with.
        info["role_sections"] = runs
        probes["boundary_role_sections"] = runs

    probes["boundary_nodes"] = sum(len(nodes) for nodes in roles.values())
    artifact = {**dict(mesh.meta.get("artifact") or {}),
                "open_boundary_info": info}
    if notes:
        provenance = dict(artifact.get("provenance") or {})
        provenance["op_notes"] = list(provenance.get("op_notes") or ()) + notes
        artifact["provenance"] = provenance
    return dataclasses.replace(mesh, meta={
        **dict(mesh.meta), "artifact": artifact, "boundary_roles": roles,
        "probes": {**dict(mesh.meta.get("probes") or {}), **probes}})


def _open_sections(mesh: Mesh) -> list[dict[str, Any]]:
    """The contiguous ocean-boundary sections the library identified, if asked.

    A recipe that never named ``identify_ocean_boundary_sections`` has none."""
    # EVERY identified section is open: a compass name would pick one, and dropping the rest numbered a multi-mouth estuary as single-mouth.
    found = (mesh.meta.get("op_results") or {}).get(
        "identify_ocean_boundary_sections")
    return [dict(section) for section in (found or [])]


OM2D = register_mesher(
    "om2d",
    build,
    kinds=("unstructured_tri",),
    namespaces=(
        OpNamespace(origin="oceanmesh", phase="sizing", names=_OCEANMESH_SIZING),
        OpNamespace(origin="oceanmesh", phase="generation", names=("enforce_mesh_gradation",)),
        OpNamespace(origin="oceanmesh", phase="clean", names=_OCEANMESH_ON_A_MESH),
        OpNamespace(origin="oceanmesh", phase="attach", names=("identify_ocean_boundary_sections",)),
        OpNamespace(origin="om2d", phase="lattice", names=_OM2D_PRIMITIVES),
    ),
    default_ops=_DEFAULT_OPS,
    # Five in-container rebuilds from one config return one mesh (shoreline-cut coastal and feature-sized harbour domains);
    # the driver's seeding of the library's medial-axis tie-break makes it hold, else a sizing op drifts per process.
    build_params=("h0",),
    deterministic=True,
)
