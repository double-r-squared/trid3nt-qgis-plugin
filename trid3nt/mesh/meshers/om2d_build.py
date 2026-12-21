"""The OceanMesh2D build behind the ``om2d`` mesher, run in this process.

Imports the CHLNDDEV ``oceanmesh`` port, so only ``om2d.py`` imports this module, lazily. The recipe's ops
arrive as ``{fn, kwargs}`` data, each called VERBATIM on the library: THIS is where the signature is the schema."""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import math

import numpy as np
import oceanmesh as om
from scipy.spatial import cKDTree
from shapely import contains_xy
from shapely.geometry import shape as _shape
from shapely.ops import unary_union

from trid3nt.inputs.geometry import METRES_PER_DEGREE
from trid3nt.mesh.meshers import MeshToolError


#: The parameters a recipe writes in METRES and the library reads in degrees.
#: The library works in DEGREES at the domain's own latitude and everything above
#: it works in metres, so stated values are converted here.
_METRE_PARAMS = ("min_edge_length", "min_edgelength", "max_edge_length")

#: The parameters whose staged raster path becomes one of the library's own DEM
#: objects before the call. The container half of the typed conversion layer.
_DEM_PARAMS = ("dem",)

#: The ops whose own precondition is ONE closed boundary walk, so the driver
#: offers each connected piece of the mesh its own call rather than handing the
#: function a domain a shoreline cut into two water bodies.
_PER_COMPONENT = ("identify_ocean_boundary_sections",)

#: The ops that return ``(faces, deleted face indices)`` and leave the nodes where they are.
_FACES_AND_DELETED = ("delete_interior_faces",)

#: What the mesh arrays answer to across the library's own clean passes: the same
#: two arrays under the names each function happens to give them.
_POINT_PARAMS = ("vertices", "points", "p")
_CELL_PARAMS = ("entities", "faces", "cells", "t")


class _EmptyAfterOp(Exception):
    """An op took the last element; the empty-mesh refusal states which one."""


def _seed_library_randomness(seed: int) -> None:
    """Bind the recipe's seed onto the one library call that draws without it."""
    # ``feature_sizing_function`` skeletonizes the shoreline through skimage's
    # ``medial_axis``, which breaks ties between equidistant skeleton pixels from
    # a generator it creates FRESH per process unless it is handed one. The
    # library passes none, so an identical recipe returns a different skeleton, a
    # different sizing lattice and a different mesh on every rebuild - measured
    # as three distinct meshes from three identical configs. The seed is bound
    # onto the module the library calls it through because the library exposes no
    # parameter to reach it by; the function itself is the library's own.
    from skimage.morphology import medial_axis

    om.edgefx.medial_axis = functools.partial(medial_axis, rng=int(seed))


def _typed(points, cells) -> tuple[np.ndarray, np.ndarray]:
    """A mesh in the dtypes every op and every reader below indexes with."""
    return np.asarray(points, dtype=float), np.asarray(cells, dtype=np.int64)


def _m_per_deg(mid_lat_deg: float) -> float:
    return METRES_PER_DEGREE * max(0.15, math.cos(math.radians(mid_lat_deg)))


def _open_faces(path) -> list:
    """The faces of the domain's edge the WATER crosses, as coordinate walks.

    Nothing staged means nothing crosses: the edge is shore the whole way round.
    """
    if not path:
        return []
    doc = json.load(open(path))
    walks = []
    for feature in (doc.get("features") or ()):
        coords = ((feature or {}).get("geometry") or {}).get("coordinates") or []
        if len(coords) >= 2:
            walks.append([(float(x), float(y)) for x, y in coords])
    return walks


def _load_geoms(path: str) -> list:
    doc = json.load(open(path))
    feats = doc.get("features") if isinstance(doc, dict) else None
    if feats is not None:
        return [_shape(f["geometry"]) for f in feats if f.get("geometry")]
    if isinstance(doc, dict) and doc.get("type") == "GeometryCollection":
        return [_shape(g) for g in doc["geometries"]]
    return [_shape(doc)]


def _outline_coords(geom) -> list[list[tuple[float, float]]]:
    """Every ring/line of a geometry as a coordinate list."""
    kind = geom.geom_type
    if kind in ("Polygon",):
        return [list(geom.exterior.coords)] + [list(r.coords) for r in geom.interiors]
    if kind in ("LineString", "LinearRing"):
        return [list(geom.coords)]
    if kind.startswith("Multi") or kind == "GeometryCollection":
        out: list[list[tuple[float, float]]] = []
        for part in geom.geoms:
            out.extend(_outline_coords(part))
        return out
    return []


def _resample(coords, step: float) -> list[tuple[float, float]]:
    """Walk a polyline at a fixed step, keeping every original vertex."""
    out: list[tuple[float, float]] = []
    for (x0, y0), (x1, y1) in zip(coords[:-1], coords[1:]):
        span = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(span / step))
        for t in np.linspace(0.0, 1.0, n, endpoint=False):
            out.append((x0 + t * (x1 - x0), y0 + t * (y1 - y0)))
    if coords:
        out.append(tuple(coords[-1]))
    return out


def _on_open_faces(points: np.ndarray, faces, tolerance: float) -> np.ndarray:
    """Which ``points`` lie on a face the water crosses (within ``tolerance``)."""
    from shapely import distance, points as as_points
    from shapely.geometry import LineString

    hit = np.zeros(points.shape[0], dtype=bool)
    for face in faces or ():
        if len(face) >= 2 and points.shape[0]:
            hit |= distance(LineString(face), as_points(points)) <= tolerance
    return hit


def _spaced(points: np.ndarray, spacing: np.ndarray) -> np.ndarray:
    """The INDICES of an ordered walk kept so each is at least its own local ``spacing`` from the last kept."""
    kept: list[int] = []
    for index, point in enumerate(points):
        if not kept or float(np.hypot(*(point - points[kept[-1]]))) >= float(spacing[index]):
            kept.append(index)
    return np.asarray(kept, dtype=np.int64)


def _thin(points: np.ndarray, spacing: float) -> np.ndarray:
    """The INDICES of points no closer together than ``spacing``, in input order."""
    kept: list[int] = []
    for index, point in enumerate(points):
        if not kept or np.min(
                np.hypot(*(np.asarray(points)[kept] - point).T)) >= spacing:
            kept.append(index)
    return np.asarray(kept, dtype=np.int64)


# The domain is a POLYGON and ``om.Shoreline`` cannot be it: that class meshes
# only water touching the region boundary and cannot mesh a fully enclosed
# interior, so the signed distance is measured against the polygon's own
# densified boundary. The triangulation is still the authentic
# ``om.generate_mesh``.
class _PolygonDomain(om.Domain):
    """A supplied polygon as an oceanmesh domain: signed distance, negative inside.

    The boundary is densified before the KD-tree, so the field is smooth."""

    def __init__(self, geoms, step: float, bbox) -> None:
        self.union = unary_union(geoms)
        pts: list[tuple[float, float]] = []
        for geom in geoms:
            for ring in _outline_coords(geom):
                pts.extend(_resample(ring, 0.5 * step))
        self.outline = np.asarray(pts, dtype=float)
        self.tree = cKDTree(self.outline)
        super().__init__(bbox, self.signed)

    def signed(self, x: np.ndarray) -> np.ndarray:
        xq = np.nan_to_num(np.asarray(x, dtype=float), nan=1.0e9)
        d, _ = self.tree.query(xq, k=1)
        inside = contains_xy(self.union, xq[:, 0], xq[:, 1])
        return np.where(inside, -d, d)


class _EdgeShoreline:
    """THE SHORELINE: the domain polygon's own edge, minus what the water crosses.

    A shoreline is where the water meets land, and the sizing functions that
    measure one read exactly four things off it - ``bbox``, ``h0``, ``mainland``
    and ``inner`` - so the polygon's outer ring stands as the mainland, its
    island rings as the inner, and the stretches an inflow, an outflow or an
    open run names are not shore and are dropped."""

    def __init__(self, rings, open_faces, step: float, bbox) -> None:
        self.bbox = bbox
        self.h0 = step
        # oceanmesh reads a polygon array as NaN-terminated rings (its own Shoreline stores the box so);
        # without the terminator ``edges.get_poly_edges`` finds no ring and distance_sizing_function fails.
        self.boubox = np.vstack((np.asarray(_boubox(bbox), dtype=float), [[np.nan, np.nan]]))
        walked = [np.asarray(_resample(list(ring), step), dtype=float)
                  for ring in rings]
        kept = [_shore_points(walk, open_faces) for walk in walked]
        self.mainland = _stacked(kept[:1])
        self.inner = _stacked(kept[1:])
        self.dropped = sum(walk.shape[0] for walk in walked) \
            - sum(part.shape[0] for part in kept)
        if not self.points.shape[0]:
            raise MeshToolError(
                "MESH_DOMAIN_HAS_NO_SHORELINE",
                "every stretch of this domain's edge is named by an inflow, an "
                "outflow or an open run, so none of it is shoreline and there is "
                "nothing for a sizing function to measure the water against. A "
                "domain has banks: state runs across the edge the water crosses "
                "and leave the rest as the wall it already is.")

    @property
    def points(self) -> np.ndarray:
        return np.vstack((self.inner, self.mainland))


def _boubox(bbox) -> list[tuple[float, float]]:
    """The region box as a closed ring, in the (xmin, xmax, ymin, ymax) order
    oceanmesh states an extent in."""
    xmin, xmax, ymin, ymax = (float(v) for v in bbox)
    return [(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax), (xmin, ymin)]


def _stacked(parts) -> np.ndarray:
    """One (N,2) array from several rings' points; empty stays (0,2)."""
    usable = [part for part in parts if part.shape[0]]
    return np.vstack(usable) if usable else np.empty((0, 2), dtype=float)


def _smallest_edge(points: np.ndarray, cells: np.ndarray) -> float:
    tri = np.asarray(points)[np.asarray(cells)]
    return float(min(np.linalg.norm(tri[:, i] - tri[:, (i + 1) % 3], axis=1).min()
                     for i in range(3)))


def _dropped_polygons(path: str, points: np.ndarray, cells: np.ndarray, edge: float) -> int:
    """Count input polygon features missing or narrower than the mesh edge."""
    from shapely.geometry import Polygon
    from trid3nt.mesh.shared.nodes import boundary_contours

    doc = json.load(open(path))
    geometries = _load_geoms(path)
    parts = [part for geometry in geometries for part in
             (geometry.geoms if geometry.geom_type == "MultiPolygon" else [geometry])]
    cuts = [_shape(item) for item in doc.get("mesh_cuts", ())]
    actual = Polygon()
    for ring in boundary_contours(cells):
        polygon = Polygon(points[np.asarray(ring, dtype=np.int64)]).buffer(0)
        actual = actual.symmetric_difference(polygon)

    def narrow(polygon) -> bool:
        rectangle = polygon.minimum_rotated_rectangle
        if rectangle.geom_type != "Polygon":
            return True
        coords = list(rectangle.exterior.coords)
        return min(math.dist(a, b) for a, b in zip(coords, coords[1:])) < edge

    count = 0
    represented = actual.boundary.buffer(edge)
    cut_boundaries = unary_union(cuts).buffer(edge) if cuts else None
    for part in parts:
        missing_part = actual.intersection(part).area <= 0.0
        missing_edge = part.exterior.difference(represented)
        if cut_boundaries is not None:
            missing_edge = missing_edge.difference(cut_boundaries)
        if narrow(part) or missing_part or not missing_edge.is_empty:
            count += 1
        for ring in part.interiors:
            island = Polygon(ring)
            if any(cut.covers(island.representative_point()) for cut in cuts):
                continue
            missing_ring = not island.boundary.difference(represented).is_empty
            if narrow(island) or missing_part or missing_ring or actual.covers(island.representative_point()):
                count += 1
    for cut in cuts:
        if narrow(cut) or actual.covers(cut.representative_point()) or not actual.intersects(cut.buffer(edge)):
            count += 1
    return count


def _shore_points(points: np.ndarray, open_faces) -> np.ndarray:
    """One walked ring, minus each open run's own stretch of it.

    A run names two points ON the edge, and the stretch it names is the SHORTER
    way round the ring between them - the same reading the boundary roles take,
    so the nodes a run will carry are the nodes the shoreline does not."""
    if points.shape[0] < 2 or not open_faces:
        return points
    keep = np.ones(points.shape[0], dtype=bool)
    tree = cKDTree(points)
    for face in open_faces:
        ends = np.asarray([face[0], face[-1]], dtype=float)
        _d, found = tree.query(ends, k=1)
        start, end = int(found[0]), int(found[1])
        if start == end:
            continue
        for index in _arc(points.shape[0], start, end):
            keep[index] = False
    return points[keep]


def _arc(size: int, start: int, end: int) -> list[int]:
    """The SHORTER of the two ways round a closed ring from ``start`` to ``end``."""
    forward = (end - start) % size
    if 2 * forward <= size:
        return [(start + step) % size for step in range(forward + 1)]
    return [(start - step) % size for step in range(size - forward + 1)]


class _Build:
    """What the pre ops act on: the domain, the sizing stack.

    A sizing SOURCE pushes onto the stack; a TRANSFORM consumes and replaces it."""

    def __init__(self, cfg: dict) -> None:
        xmin, ymin, xmax, ymax = (float(v) for v in cfg["bbox"])
        self.bbox = (xmin, xmax, ymin, ymax)
        self.mpd = _m_per_deg(0.5 * (ymin + ymax))
        self.min_deg = float(cfg["h0"]) / self.mpd
        self.max_deg = float(cfg["max_edge_length_m"]) / self.mpd
        self.region = om.Region(extent=self.bbox, crs="EPSG:4326")
        self.notes: list[str] = []
        self.active: list[str] = []
        self.threaded: dict[str, dict] = {}
        self.sizing: list = []
        self.rim = np.empty((0, 2), dtype=float)
        self.rim_walk = np.empty(0, dtype=np.int64)
        self.rim_target = None
        self.rim_tolerance = None
        self.smoothed = None
        geoms = _load_geoms(cfg["domain_geojson"])
        self.sdf = _PolygonDomain(geoms, self.min_deg, self.bbox)
        self.domain_rings = [ring for geom in geoms
                             for ring in _outline_coords(geom)]
        open_faces = _open_faces(cfg.get("open_runs_geojson"))
        self.open_faces = open_faces
        self.shoreline = _EdgeShoreline(self.domain_rings, open_faces,
                                        self.min_deg, self.bbox)
        self.active.append("polygon_sdf(interior)")
        self.active.append(
            "edge_shoreline(%d points, %d dropped to %d open run(s))"
            % (self.shoreline.points.shape[0], self.shoreline.dropped,
               len(open_faces)))

    # -- the environment a pre op's unstated parameters are filled from ---- #
    def environment(self) -> dict:
        return {
            "shoreline": self.shoreline,
            "signed_distance_function": self.sdf,
            "bbox": self.bbox,
            "region": self.region,
            "grid": self.combined(),
            "edge_lengths": list(self.sizing),
        }

    def combined(self):
        """The one sizing object the stack currently amounts to, or ``None``."""
        if not self.sizing:
            return None
        # One object, held: a later op (the rim, a region) writes onto it and the generation must read that same object back.
        if len(self.sizing) > 1:
            self.active.append("compute_minimum(%d sizing functions)" % len(self.sizing))
            self.sizing = [om.compute_minimum(self.sizing)]
        return self.sizing[0]

    def edge_length(self):
        """What ``generate_mesh`` is handed: the declared sizing stack."""
        combined = self.combined()
        if combined is not None:
            return combined
        raise MeshToolError("MESH_SIZING_REQUIRED", "OceanMesh generation needs a sizing operation; declare one before building.")

    def domain(self):
        """The domain ``generate_mesh`` cuts from."""
        return self.sdf

    def pfix(self, points) -> np.ndarray:
        """DistMesh locks the rim and any stated interior points."""
        if points is None:
            return self.rim
        message = "pfix takes longitude/latitude pairs inside the domain."
        try:
            fixed = np.asarray(points, dtype=float)
        except (ValueError, TypeError) as exc:
            raise MeshToolError("MESH_PFIX_INVALID", message) from exc
        if fixed.ndim != 2 or fixed.shape[1] != 2 or not contains_xy(self.sdf.union, *fixed.T).all():
            raise MeshToolError("MESH_PFIX_INVALID", message)
        return np.vstack((self.rim, np.unique(fixed, axis=0)))


def set_region_size(build: _Build, geometry: str, edge_length_m: float) -> None:
    """Write a target edge inside a drawn region onto the current sizing lattice.

    Onto the lattice, not into the triangulator: the transition obeys gradation."""
    grid = build.combined()
    if grid is None or not hasattr(grid, "create_grid"):
        raise ValueError(
            "set_region_size writes onto a sizing lattice and this recipe has "
            "built none yet; declare a sizing op before it, or size the whole "
            "domain with h0")
    geom = unary_union(_load_geoms(geometry))
    target = float(edge_length_m) / build.mpd
    _seed(grid, build, lambda flat: contains_xy(geom, flat[:, 0], flat[:, 1]),
          target)
    build.active.append("region(edge_length=%.0fm)" % float(edge_length_m))


def set_rim_size(build: _Build, edge_length_m: float | None = None,
                 tolerance: float = 2.0, constrain: bool = True) -> None:
    """Size the DOMAIN RIM at a declared edge and lock it into the mesh.

    ``edge_length_m`` defaults to h0."""
    if not build.domain_rings:
        raise ValueError(
            "set_rim_size sizes the domain's own outline and this domain states "
            "none; it is the extent's box or a supplied polygon's rings")
    # Nothing else sizes the rim. A sizing function measures the SHORELINE - the
    # feature width, the distance to a line, the wavelength over a depth - and
    # the extent's own box is none of those, so the lattice there falls to the
    # coarsest edge and the rim comes back an order of magnitude past the ask.
    # That is the boundary a solver forces its open condition on, so its spacing
    # is the ask's to state. ORDER: after the sizing ops, before the gradation.
    target = (build.min_deg if edge_length_m is None
              else float(edge_length_m) / build.mpd)
    ring: list[tuple[float, float]] = []
    # A WALK POSITION per outline point, with a gap between rings so no two
    # points of different rings ever read as neighbours. It is what lets the
    # measurement tell a rim EDGE from a chord across the land the domain cut
    # out of the rim, whose two ends are both rim points and are not neighbours.
    walk: list[int] = []
    cursor = 0
    for coords in build.domain_rings:
        piece = _resample(list(coords), target)
        ring.extend(piece)
        walk.extend(range(cursor, cursor + len(piece)))
        cursor += len(piece) + 2
    points = np.asarray(ring, dtype=float)
    positions = np.asarray(walk, dtype=np.int64)
    grid = build.combined()
    sized = grid is not None and hasattr(grid, "create_grid")
    # The stretches where the extent's box crosses open water are locked like the rest of the rim (the mesh follows the
    # straight edge) but spaced at the sizing field's own edge there: open water past the box is not the area of
    # interest, and only the ask's shoreline is held to the rim's edge.
    on_open = _on_open_faces(points, build.open_faces, 0.5 * target)
    keep = np.sort(np.concatenate((
        np.flatnonzero(~on_open)[_thin(points[~on_open], target)],
        np.flatnonzero(on_open)[_spaced(points[on_open], grid.build_interpolant().eval(points[on_open])
                                        if sized and on_open.any() else np.full(int(on_open.sum()), target))])))
    shore = ~on_open[keep]
    points, positions = points[keep], positions[keep]
    build.rim_target = target
    # ``tolerance`` is the band the built rim is MEASURED in, as a factor either
    # side of the ask. A relaxation places nodes, it does not lay them out: an
    # edge between two nodes it settled runs a little under and a little over
    # whatever the lattice asked for, and twice the ask is the spread a
    # triangulation at one size word actually holds. Measured and reported
    # against the build, asserted by none.
    build.rim_tolerance = float(tolerance)
    # ``constrain`` locks the resampled rim as mesh nodes, which is what makes
    # the spacing a fact rather than a target the relaxation may drift off; the
    # passes that move a constrained cut decline themselves, as around an
    # obstacle.
    if constrain:
        # Not strictly inside: a rim point IS the boundary, so on a supplied
        # polygon its signed distance is zero and a strict test drops the whole
        # outline. Half an edge outside is the band a node can be pulled back
        # from; anything past it is the land a shoreline cut out of the rim.
        wet = build.sdf.eval(points) < 0.5 * target
        build.rim, build.rim_walk = points[wet], positions[wet]
    else:
        build.rim = np.empty((0, 2), dtype=float)
        build.rim_walk = np.empty(0, dtype=np.int64)
    if sized:
        if shore.any():
            tree = cKDTree(points[shore])
            _seed(grid, build, lambda flat: tree.query(flat, k=1)[0] <= target,
                  target)
    elif not math.isclose(target, build.min_deg):
        # Locked but not SIZED: with no lattice built yet there is nothing to
        # write the rim's edge onto, so the elements behind the rim keep whatever
        # the ask and the ceiling gave them and the transition is a fan of
        # slivers. Declare this op after the sizing ops and before the gradation.
        # A rim at the size word itself has no step to grade: with no lattice the
        # whole domain is uniform at exactly that edge.
        build.notes.append(
            "set_rim_size locked the rim at %.0f m but sized no lattice: no "
            "sizing op had built one yet, so the elements behind the rim are "
            "not graded into it" % (target * build.mpd))
    build.active.append("rim(edge_length=%.0fm,constrained=%d)"
                        % (target * build.mpd, int(build.rim.shape[0])))


def _seed(grid, build: _Build, inside, target: float) -> None:
    """Write ``target`` into a sizing lattice wherever ``inside`` says, in place."""
    xg, yg = grid.create_grid()
    flat = np.column_stack([xg.ravel(), yg.ravel()])
    values = np.asarray(grid.values, dtype=float)
    mask = np.asarray(inside(flat)).reshape(xg.shape)
    values = np.where(mask, np.minimum(values, target), values)
    grid.values = values
    grid.hmin = float(np.nanmin(values[np.isfinite(values) & (values > 0)]))
    grid.build_interpolant()


_PRIMITIVES = {"set_region_size": set_region_size,
               "set_rim_size": set_rim_size}


def _resolve(name: str):
    """The callable behind an op name: our primitive, else the library's own."""
    if name in _PRIMITIVES:
        return _PRIMITIVES[name]
    fn = getattr(om, name, None)
    if fn is None or not callable(fn):
        raise ValueError(
            "oceanmesh has no function %r (this driver runs %s)"
            % (name, getattr(om, "__version__", "?")))
    return fn


def _bind(fn, kwargs: dict, env: dict, mpd: float,
          report: dict) -> dict:
    """Fill what the recipe left unstated from the environment -> the real call.

    THE SIGNATURE IS THE SCHEMA: a required parameter neither supplies refuses."""
    signature = inspect.signature(fn)
    bound = {}
    threaded: dict[str, object] = {}
    for name, value in kwargs.items():
        bound[name] = _as_library_value(name, value, mpd, env)
    for name, prm in signature.parameters.items():
        if name in bound or prm.kind in (prm.VAR_POSITIONAL, prm.VAR_KEYWORD):
            continue
        if env.get(name) is not None:
            bound[name] = env[name]
            if name in _METRE_PARAMS:
                threaded[name] = round(float(env[name]) * mpd, 3)
            continue
        if prm.default is prm.empty:
            raise ValueError(
                "%s needs %r and neither the recipe nor this domain supplies it "
                "(the domain stages %s)"
                % (getattr(fn, "__name__", "the op"), name,
                   sorted(k for k, v in env.items() if v is not None)))
    if threaded:
        report["threaded_m"] = threaded
    try:
        signature.bind(**bound)
    except TypeError as exc:
        raise ValueError("%s: %s" % (getattr(fn, "__name__", "the op"), exc)) from exc
    return bound


def _as_library_value(name: str, value, mpd: float, env: dict):
    """One stated kwarg in the units and the type the library reads it in."""
    if name in _METRE_PARAMS and isinstance(value, (int, float)):
        return float(value) / mpd
    if name == "bounds" and isinstance(value, (list, tuple)):
        return [[float(row[0]) / mpd, float(row[1]) / mpd, *row[2:]] for row in value]
    if name in _DEM_PARAMS and isinstance(value, str):
        if env.get("region") is None:
            raise ValueError(
                "a staged raster becomes one of the library's own DEM objects "
                "over the domain's REGION, and the ops that run after generation "
                "are handed a mesh rather than a domain; declare %r on a sizing "
                "op instead" % name)
        path = _lonlat_raster(value)
        return om.DEM(path) if env.get("_dem_full") else om.DEM(path, bbox=env["region"])
    return value


def _lonlat_raster(path: str) -> str:
    """The raster at ``path`` in EPSG:4326, written beside it; the library reads a DEM in its native CRS, not in the degrees it sizes in."""
    import rasterio
    from rasterio.warp import Resampling, calculate_default_transform, reproject

    with rasterio.open(path) as src:
        if src.crs is None or src.crs.to_epsg() == 4326:
            return path
        transform, width, height = calculate_default_transform(
            src.crs, "EPSG:4326", src.width, src.height, *src.bounds)
        out = path + ".lonlat.tif"
        meta = {**src.meta, "crs": "EPSG:4326", "transform": transform,
                "width": width, "height": height}
        with rasterio.open(out, "w", **meta) as dst:
            for band in range(1, src.count + 1):
                reproject(rasterio.band(src, band), rasterio.band(dst, band),
                          resampling=Resampling.bilinear)
    return out


def _is_mesh(result) -> bool:
    """Did this op hand back a triangulation rather than a measurement?"""
    return (isinstance(result, (tuple, list)) and len(result) >= 2
            and isinstance(result[0], np.ndarray) and result[0].ndim == 2
            and result[0].shape[1] == 2
            and isinstance(result[1], np.ndarray) and result[1].ndim == 2
            and result[1].shape[1] in (3, 4))


def op_build(cfg: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    """Generate the mesh -> ``(points lon/lat, cells, pfix, stats)``."""
    _seed_library_randomness(int(cfg.get("seed", 0)))
    build = _Build(cfg)
    reports: list[dict] = []

    for entry in cfg.get("pre_ops") or []:
        name = str(entry["fn"])
        fn = _resolve(name)
        report = {"op": name}
        if name in _PRIMITIVES:
            fn(build, **dict(entry.get("kwargs") or {}))
            reports.append(report)
            continue
        env = build.environment()
        env["_dem_full"] = name == "bathymetric_gradient_sizing_function"
        transform = "grid" in inspect.signature(fn).parameters \
            or "edge_lengths" in inspect.signature(fn).parameters
        bound = _bind(fn, dict(entry.get("kwargs") or {}), env, build.mpd, report)
        result = fn(**bound)
        build.sizing = [result] if transform else [*build.sizing, result]
        report["kind"] = "transform" if transform else "source"
        reports.append(report)
        build.active.append(name)

    edge_length = build.edge_length()
    pfix = build.pfix(cfg.get("pfix"))
    points, cells = _typed(*om.generate_mesh(
        build.domain(), edge_length, bbox=build.bbox,
        seed=int(cfg.get("seed", 0)),
        pfix=(pfix if pfix.shape[0] else None)))

    gaps: dict[str, float | None] = {}

    def record(stage: str, nodes) -> None:
        if pfix.shape[0]:
            d, _ = cKDTree(np.asarray(nodes, dtype=float)).query(pfix, k=1)
            gaps[stage] = round(float(d.max()) * build.mpd, 2)

    def guard(stage: str, nodes) -> bool:
        """Did this pass walk the mesh off the outline it was constrained to?

        ``delete_boundary_faces`` cannot tell a constrained cut from a sliver."""
        record(stage, nodes)
        if not pfix.shape[0] or gaps[stage] <= gaps["generated"]:
            return False
        build.notes.append(
            "%s reverted: it moved the constrained cut %.1f m, so the change was "
            "declined and the elements along the cut stand as generated"
            % (stage, gaps[stage] - gaps["generated"]))
        gaps[stage] = gaps["generated"]
        return True

    record("generated", points)
    env_extra = {"pfix": (pfix if pfix.shape[0] else None)}
    points, cells, _ = _run_mesh_ops(
        cfg.get("post_ops") or [], points, cells, None, build.mpd, reports,
        env_extra, on_pass=guard, notes=build.notes)

    if cells.shape[0] == 0:
        # Every number below reduces over the elements, so a generation that
        # yielded none reaches the caller as a zero-size numpy reduction rather
        # than as what it is: an edge length the domain cannot hold.
        raise ValueError(
            "the domain came back with NO elements at the declared resolution "
            f"(h0={cfg['h0']}, "
            f"max_edge_length_m={cfg['max_edge_length_m']})"
            + ("; " + "; ".join(build.notes) if build.notes else "")
            + "; declare an edge length this domain can hold, or a domain that "
            "holds this edge length")
    used = np.unique(cells)
    if used.shape[0] != points.shape[0]:
        remap = np.full(points.shape[0], -1, dtype=np.int64)
        remap[used] = np.arange(used.shape[0])
        points = points[used]
        cells = remap[cells]

    tri = points[cells]
    seg = np.sqrt(np.concatenate([
        ((tri[:, 1] - tri[:, 0]) ** 2).sum(1),
        ((tri[:, 2] - tri[:, 1]) ** 2).sum(1),
        ((tri[:, 0] - tri[:, 2]) ** 2).sum(1)])) * build.mpd
    from trid3nt.mesh.meshers.om2d import _clean_once

    accepted_points, accepted_cells, _ = _clean_once(points, cells)
    dropped = _dropped_polygons(cfg["domain_geojson"], accepted_points, accepted_cells,
                                _smallest_edge(accepted_points, accepted_cells))
    stats = {
        "dropped_polygons": dropped,
        "rim_edge_length_m": _rim_edges(points, cells, build),
        "engine": "oceanmesh(CHLNDDEV OceanMesh2D port) v%s"
                  % getattr(om, "__version__", "?"),
        "sizing_functions": build.active,
        "ops": reports,
        # Always None: the shoreline is the domain polygon's own edge, which is
        # the outline the caller handed over and is never smoothed under it.
        "shoreline_smoothed": build.smoothed,
        "shoreline_points": int(build.shoreline.points.shape[0]),
        "seed": int(cfg.get("seed", 0)),
        "h0": cfg["h0"],
        "max_edge_length_m": cfg["max_edge_length_m"],
        "constrained_points": int(pfix.shape[0]),
        # What each post op cost the constraint, in metres.
        "pfix_gap_m": gaps,
        "clean_notes": build.notes,
        "n_points": int(points.shape[0]),
        "n_cells": int(cells.shape[0]),
        "edge_min_m": round(float(seg.min()), 1),
        "edge_median_m": round(float(np.median(seg)), 1),
        "edge_max_m": round(float(seg.max()), 1),
    }
    return points, cells, pfix, stats


def _rim_edges(points, cells, build: _Build) -> dict:
    """The RIM's edge lengths against the ask, in metres.

    Every build reports them: no sizing function measures the extent's rim."""
    xy = np.asarray(points, dtype=float)
    counts: dict[tuple[int, int], int] = {}
    for cell in cells:
        for a, b in ((cell[0], cell[1]), (cell[1], cell[2]), (cell[2], cell[0])):
            key = (int(a), int(b)) if a < b else (int(b), int(a))
            counts[key] = counts.get(key, 0) + 1
    edges = [(a, b) for (a, b), n in counts.items() if n == 1]
    # WHICH edges: the ones on the outline a rim op sized, when one did - a
    # domain boundary is part rim and part shoreline, and holding the shoreline
    # to the rim's ask would report the land as a rim failure. With no rim op
    # the whole boundary is measured, because none of it was sized; and without
    # a verdict, because the band a rim is held to is a kwarg of the op that
    # sized it and an unsized rim declared none.
    measured = "every boundary edge (no rim op sized this domain)"
    if build.rim.shape[0]:
        _, nearest = cKDTree(xy).query(build.rim, k=1)
        at = {int(node): int(position)
              for node, position in zip(nearest, build.rim_walk)}
        edges = [(a, b) for a, b in edges
                 if a in at and b in at and abs(at[a] - at[b]) == 1]
        measured = "the boundary edges on the outline the rim op sized"
    lengths = np.array([float(np.hypot(*(xy[b] - xy[a]))) * build.mpd
                        for a, b in edges])
    if lengths.size == 0:
        return {}
    asked = (build.min_deg if build.rim_target is None
             else build.rim_target) * build.mpd
    report = {
        "asked_m": round(float(asked), 2),
        "edges": int(lengths.shape[0]),
        "min_m": round(float(lengths.min()), 2),
        "median_m": round(float(np.median(lengths)), 2),
        "max_m": round(float(lengths.max()), 2),
        "over_ask_median": round(float(np.median(lengths)) / asked, 2),
        "over_ask_max": round(float(lengths.max()) / asked, 2),
        "measured": measured,
    }
    if build.rim_tolerance is not None:
        report["tolerance"] = build.rim_tolerance
        report["within_tolerance"] = bool(
            lengths.min() >= asked / build.rim_tolerance
            and lengths.max() <= asked * build.rim_tolerance)
    return report


def _run_mesh_ops(ops, points, cells, bed, mpd: float, reports: list,
                  env_extra: dict, *, on_pass=None,
                  notes: list) -> tuple[np.ndarray, np.ndarray, dict]:
    """Run the ops that act on a generated mesh, verbatim, in declared order.

    A triangulation replaces the mesh; a measurement is recorded under its name."""
    results: dict = {}
    for entry in ops:
        name = str(entry["fn"])
        fn = _resolve(name)
        report = {"op": name}
        held = (points, cells)
        kwargs = dict(entry.get("kwargs") or {})
        try:
            if name in _PER_COMPONENT:
                result = _over_components(fn, kwargs, points, cells, bed, mpd,
                                          report, env_extra)
            else:
                env = {**dict.fromkeys(_POINT_PARAMS, points),
                       **dict.fromkeys(_CELL_PARAMS, cells),
                       "topobathymetry": bed, **env_extra}
                result = fn(**_bind(fn, kwargs, env, mpd, report))
        except Exception as exc:  # noqa: BLE001 -- re-raised as a typed refusal
            raise ValueError(
                "the op %r stopped inside the library, so the mesh is left "
                "partially processed and is refused rather than solved: %r%s"
                % (name, exc, "; " + "; ".join(notes) if notes else "")) from exc
        if name in _FACES_AND_DELETED:
            result, deleted = (points, result[0]), result[1]
            report["deleted_faces"] = int(len(deleted))
        if _is_mesh(result):
            points, cells = _typed(result[0], result[1])
            if cells.shape[0] == 0:
                notes.append("%s removed the last element" % name)
                raise _EmptyAfterOp(name)
            if on_pass is not None and on_pass(name, points):
                points, cells = held
                report["reverted"] = True
            report["nodes"] = int(points.shape[0])
            report["elements"] = int(cells.shape[0])
        else:
            results[name] = _measurement(name, result, points, cells, bed)
            report["measured"] = True
        reports.append(report)
    return points, cells, results


def _measurement(name: str, result, points, cells, bed) -> object:
    """One measuring op's result, as the neutral record the host reads back."""
    if name in _PER_COMPONENT:
        return result
    return result if isinstance(result, (int, float, str, bool, type(None))) \
        else np.asarray(result).tolist()


def _over_components(fn, kwargs: dict, points, cells, bed, mpd: float,
                     report: dict, env_extra: dict) -> list[dict]:
    """Call a boundary-walk op once per boundary WALK -> the sections it found.

    The runs come back in the whole mesh's numbering."""
    out: list[dict] = []
    pieces = _components(cells, points.shape[0])
    report["components"] = len(pieces)
    report["contours"] = 0
    for mask in pieces:
        kept = np.unique(cells[mask])
        remap = np.full(points.shape[0], -1, dtype=np.int64)
        remap[kept] = np.arange(kept.shape[0])
        sub_cells = remap[cells[mask]]
        sub_points = points[kept]
        sub_bed = None if bed is None else np.asarray(bed)[kept]
        env = {**dict.fromkeys(_POINT_PARAMS, sub_points),
               **dict.fromkeys(_CELL_PARAMS, sub_cells),
               "topobathymetry": sub_bed, **env_extra}
        # The op's own precondition, honoured rather than compensated for: the
        # walk it indexes into traces ONE closed contour, and the library starts
        # it at whichever boundary edge sorts first - so on a holed or two-body
        # domain WHICH rim it traced was an accident of node numbering and every
        # other rim was invisible to it. Each contour gets its own call, from a
        # declared start node, outer rim first.
        for rim, first in enumerate(_contour_starts(sub_cells, sub_points)):
            report["contours"] += 1
            with _walk_from(first):
                ends = fn(**_bind(fn, kwargs, env, mpd, report))
                out += [{**s, "rim": rim}
                        for s in _sections(ends, sub_points, sub_cells, sub_bed,
                                           kept, first)]
    return out


@contextlib.contextmanager
def _walk_from(first: int):
    """Run the block with the library's boundary walk started at ``first``."""
    import oceanmesh.boundary as boundary

    # ``get_winded_boundary_edges`` takes the start vertex as ``vFirst`` and
    # returns the ONE contour it walks from there; identify_ocean_boundary_
    # sections calls it without one, so the start - and with it the contour -
    # falls to whichever boundary edge the library's unique-row sort put first.
    # The parameter is bound on the module the caller reaches it through,
    # because the caller exposes no way to pass it; the walk is the library's.
    original = boundary.get_winded_boundary_edges
    boundary.get_winded_boundary_edges = functools.partial(
        original, vFirst=int(first))
    try:
        yield
    finally:
        boundary.get_winded_boundary_edges = original


def _contour_starts(cells, points) -> list[int]:
    """One start node per boundary contour, outer rim first (by enclosed area).

    The library's own walk, asked repeatedly from the lowest unvisited node."""
    from oceanmesh.edges import get_boundary_edges, get_winded_boundary_edges

    remaining = set(int(n) for n in np.unique(get_boundary_edges(cells)))
    found: list[tuple[float, int]] = []
    while remaining:
        first = min(remaining)
        walk = _walk_nodes(get_winded_boundary_edges(cells, vFirst=first))
        remaining -= set(walk)
        xy = np.asarray(points, dtype=float)[walk]
        area = 0.5 * abs(float(np.sum(
            xy[:, 0] * np.roll(xy[:, 1], -1) - np.roll(xy[:, 0], -1) * xy[:, 1])))
        found.append((area, first))
    return [first for _area, first in sorted(found, reverse=True)]


def _walk_nodes(winded) -> list[int]:
    """The nodes of one winded edge walk, in walk order, each once."""
    flat = np.asarray(winded).flatten()
    first_seen = np.unique(flat, return_index=True)[1]
    return [int(flat[i]) for i in sorted(first_seen)]


def _components(cells: np.ndarray, npoin: int) -> list[np.ndarray]:
    """The connected pieces of a triangulation, as boolean cell masks.

    A shoreline-cut domain can come back as two water bodies in one array."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    rows = np.repeat(np.arange(cells.shape[0]), 3)
    incidence = coo_matrix(
        (np.ones(rows.shape[0]), (rows, cells.ravel())),
        shape=(cells.shape[0], npoin))
    count, label = connected_components(incidence @ incidence.T, directed=False)
    return [label == k for k in range(count)]


def _sections(ends, points, cells, bed, node_ids, first: int) -> list[dict]:
    """Section ENDPOINTS as the runs of nodes between them, in walk order.

    ``node_ids`` maps this piece's numbering back onto the whole mesh's."""
    from oceanmesh.edges import get_winded_boundary_edges

    # The walk the endpoints index into is rebuilt with the same library call
    # FROM THE SAME START: a walk from anywhere else is a different contour, or
    # the same one cut at a different place.
    walk = _walk_nodes(get_winded_boundary_edges(cells, vFirst=int(first)))
    at = {node: index for index, node in enumerate(walk)}
    out: list[dict] = []
    for start, stop in ends:
        i, j = at.get(int(start)), at.get(int(stop))
        if i is None or j is None:
            continue
        run = walk[i:j + 1] if i <= j else walk[i:] + walk[:j + 1]
        out.append({
            "nodes": [int(node_ids[n]) for n in run],
            "node_count": len(run),
            "mean_bed_m": round(float(np.asarray(bed)[run].mean()), 3),
            "min_bed_m": round(float(np.asarray(bed)[run].min()), 3),
            "centroid": [round(float(points[run, 0].mean()), 6),
                         round(float(points[run, 1].mean()), 6)],
        })
    return out


def op_post(cfg: dict, points: np.ndarray, cells: np.ndarray, bed: np.ndarray | None
            ) -> tuple[np.ndarray, np.ndarray, dict]:
    """Run ops over a mesh the host holds -> ``(points, cells, {ops, results, clean_notes})``."""
    points = np.asarray(points, dtype=float)
    cells = np.asarray(cells, dtype=np.int64)
    bed = np.asarray(bed, dtype=float) if bed is not None else None
    mpd = _m_per_deg(0.5 * (float(points[:, 1].min()) + float(points[:, 1].max())))
    reports: list[dict] = []
    notes: list[str] = []
    env_extra = {}
    points, cells, results = _run_mesh_ops(
        cfg.get("ops") or [], points, cells, bed, mpd, reports, env_extra,
        notes=notes)
    return points, cells, {"ops": reports, "results": results, "clean_notes": notes}
