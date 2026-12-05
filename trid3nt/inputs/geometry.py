"""Reading a GEOMETRY SOURCE, shared by the generic geometry primitives.

ONE reader for a layer object, the uri it carries, a path on disk or inline GeoJSON.
Geometry TYPES are never inferred: the document comes back flattened to its geometries.
"""

from __future__ import annotations

import json
import os
import tempfile
from types import MappingProxyType
from typing import Any, Mapping

__all__ = ["COS_LAT_FLOOR", "GeometryReadError", "MAX_PX_PER_AXIS", "METRES_PER_DEGREE", "artifact_class", "covered_fraction",
           "flatten_features", "flatten_geometries", "read_geometry_doc", "source_uri", "utm_epsg_for"]


#: Metres in one degree of latitude, which every degree-to-metre step reads.
METRES_PER_DEGREE = 111_320.0

#: The least cos(latitude) a degree-to-metre step along longitude takes, so the scale stays finite at a pole.
COS_LAT_FLOOR = 0.01

#: Cells along one axis a fetched window may span before a fetcher refuses rather than coarsens.
MAX_PX_PER_AXIS = 4000


class GeometryReadError(RuntimeError):
    """A typed geometry-read refusal: an error code plus what to supply instead."""

    error_code: str
    retryable: bool = False

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


def utm_epsg_for(lon: float, lat: float) -> int:
    """The WGS84 UTM zone EPSG a lon/lat falls in - THE one implementation.
    Clamped to the 60 real zones, so a longitude at or past the antimeridian reads
    the edge zone rather than a code no CRS registry carries."""
    zone = min(60, max(1, int((float(lon) + 180.0) // 6.0) + 1))
    return (32600 if float(lat) >= 0.0 else 32700) + zone


def source_uri(source: Any) -> Any:
    """The uri a layer/artifact value carries, or the value itself.
    A model with a ``uri``, a mapping carrying one, and a bare path all name the
    same file, so all three enter here."""
    uri = getattr(source, "uri", None)
    if uri is not None and not isinstance(uri, (str, os.PathLike)):
        uri = None
    if uri is None and isinstance(source, Mapping):
        uri = source.get("uri")
    return source if uri is None else uri


def read_geometry_doc(source: Any) -> dict[str, Any]:
    """A geometry source -> GeoJSON, whatever vector format it arrived in."""
    from trid3nt.routines._hydrology_common import _stage_uri_local

    resolved = source_uri(source)
    import geopandas as gpd

    if isinstance(resolved, gpd.GeoDataFrame):
        if resolved.crs is None:
            raise GeometryReadError("GEOMETRY_CRS_MISSING", "A vector input needs a CRS.")
        from .link_values import _METADATA

        return {**json.loads(resolved.to_crs(4326).to_json()),
                **{key: item for key in _METADATA if (item := resolved.attrs.get(key)) is not None}}
    if not isinstance(resolved, Mapping) and hasattr(resolved, "__geo_interface__"):
        return dict(resolved.__geo_interface__)
    if isinstance(resolved, Mapping):
        return dict(resolved)
    text = (os.fspath(resolved) if isinstance(resolved, os.PathLike) else str(resolved)).strip()
    if text.startswith("{"):
        return json.loads(text)
    if text.lower().endswith((".geojson", ".json")):
        with tempfile.TemporaryDirectory(prefix="trid3nt_geom_") as tmpdir:
            with open(_stage_uri_local(text, tmpdir, "geometry"),
                      encoding="utf-8") as handle:
                return json.load(handle)
    if not (text.startswith("s3://") or os.path.exists(text)):
        raise GeometryReadError(
            "GEOMETRY_SOURCE_UNREADABLE",
            f"the geometry {source!r} could not be read: it is neither inline "
            "GeoJSON, an object-store uri, nor a file on disk.")
    import geopandas as gpd

    with tempfile.TemporaryDirectory(prefix="trid3nt_geom_") as tmpdir:
        path = _stage_uri_local(text, tmpdir, "geometry")
        frame = (gpd.read_parquet(path) if path.lower().endswith(".parquet") else gpd.read_file(path))
        if frame.crs is None:
            raise GeometryReadError("GEOMETRY_CRS_MISSING", "A vector input needs a CRS.")
        frame = frame.to_crs(4326)
        # A date-typed column is no JSON: it reads back as the ISO 8601 text of its instant, never dropped.
        for column in frame.columns[frame.dtypes.astype(str).str.startswith("datetime")]:
            frame[column] = frame[column].map(lambda t: None if t is None or t != t else t.isoformat())
        return json.loads(frame.to_json())


def flatten_features(doc: Any) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """A GeoJSON document -> ``(geometry, properties)`` for each geometry, collections walked through.
    A geometry bare of a Feature, or inside a GeometryCollection, carries its enclosing Feature's properties (none: an empty mapping)."""
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def walk(geometry: Any, properties: Mapping[str, Any]) -> None:
        if not isinstance(geometry, Mapping):
            return
        kind = str(geometry.get("type") or "")
        if kind == "GeometryCollection":
            for part in geometry.get("geometries") or ():
                walk(part, properties)
        elif kind == "Feature":
            held = geometry.get("properties")
            walk(geometry.get("geometry"), held if isinstance(held, Mapping) else {})
        elif kind == "FeatureCollection":
            for feature in geometry.get("features") or ():
                walk(feature, properties)
        elif kind:
            out.append((dict(geometry), dict(properties)))

    walk(doc if isinstance(doc, Mapping) else None, {})
    return out


def flatten_geometries(doc: Any) -> list[dict[str, Any]]:
    """A GeoJSON document -> its geometries, collections walked through.
    Features LOSE their properties: a document mixing two sources would otherwise
    carry two attribute schemas under one set of column names."""
    return [geometry for geometry, _ in flatten_features(doc)]


#: The TIN suffixes a built mesh's display face arrives under. Anything else is
#: read as a vector document of polygons.
_MESH_SUFFIXES = (".2dm",)


def _covering_line(source: Any) -> Any:
    """The one line a coverage is measured along, in EPSG:4326."""
    from shapely.geometry import shape as _shape
    from shapely.ops import unary_union

    parts = [_shape(g) for g in flatten_geometries(read_geometry_doc(source))
             if str(g.get("type") or "") in ("LineString", "MultiLineString")]
    if not parts:
        raise GeometryReadError(
            "COVERAGE_NO_LINE",
            f"the layer {source!r} carries no polyline, so there is no line to "
            "measure coverage along.")
    return unary_union(parts)


def _in_polygons(line_4326: Any, source: Any) -> tuple[float, float, int]:
    """``(covered_m, length_m, epsg)`` of the line inside the polygons handed in."""
    from pyproj import Transformer
    from shapely.geometry import shape as _shape
    from shapely.ops import transform as _transform, unary_union

    polys = [_shape(g).buffer(0) for g in flatten_geometries(read_geometry_doc(source))
             if str(g.get("type") or "") in ("Polygon", "MultiPolygon")]
    if not polys:
        raise GeometryReadError(
            "COVERAGE_NO_AREA",
            f"the layer {source!r} carries no polygon, so there is no area the "
            "line could lie inside.")
    epsg = utm_epsg_for(float(line_4326.centroid.x), float(line_4326.centroid.y))
    to_utm = Transformer.from_crs(4326, epsg, always_xy=True).transform
    line_m = _transform(to_utm, line_4326)
    area_m = _transform(to_utm, unary_union(polys))
    if line_m.length <= 0.0:
        return (0.0, 0.0, epsg)
    return (float(line_m.intersection(area_m).length), float(line_m.length), epsg)


def _in_mesh_cells(line: Any, uri: str, epsg: int | None) -> tuple[float, float, int]:
    """``(covered_m, length_m, epsg)`` of the line inside a mesh's own cells.

    Per-cell lengths are summed, never unioned: a triangulation tiles without overlap."""
    import numpy as np
    import shapely
    from shapely.geometry import LineString

    from trid3nt.mesh.shared.nodes import (
        read_accepted_mesh_nodes, read_centerline_utm,
    )

    if not epsg:
        raise GeometryReadError(
            "COVERAGE_UNPROJECTED",
            f"the mesh face {uri!r} carries its nodes in metres but names no "
            "projected zone, so the line cannot be placed on it.")
    points_utm, cells, _bed, _lonlat = read_accepted_mesh_nodes(uri, utm_epsg=None)
    line_m = LineString(read_centerline_utm(line, int(epsg)))
    if line_m.length <= 0.0:
        return (0.0, 0.0, int(epsg))
    rings = np.asarray(points_utm, dtype=float)[np.asarray(cells, dtype=np.int64)]
    cell_polygons = shapely.polygons(np.concatenate([rings, rings[:, :1]], axis=1))
    touched = shapely.STRtree(cell_polygons).query(line_m, predicate="intersects")
    covered = sum(float(line_m.intersection(cell_polygons[i]).length) for i in touched)
    return (min(covered, float(line_m.length)), float(line_m.length), int(epsg))


def covered_fraction(line: Any, within: Any,
                     within_epsg: int | None = None) -> dict[str, Any]:
    """How much of a LINE lies inside an area, as a fraction, plus its note.

    The area is polygons (what a water-body source maps) or the cells of a built
    mesh (what a triangulation actually holds), read off the file it arrived in.
    Lengths are metres in the line's own UTM zone; a line that misses the area is zero."""
    line_4326 = _covering_line(line)
    uri = str(source_uri(within) or "")
    if uri.lower().endswith(_MESH_SUFFIXES):
        covered, length, epsg = _in_mesh_cells(line, uri, within_epsg)
        kind = "mesh cells"
        remedy = (" A finer resolution, a declared sizing function or a supplied "
                  "mesh is how more of it gets held.")
    else:
        covered, length, epsg = _in_polygons(line_4326, within)
        kind = "polygons"
        remedy = ""
    fraction = (covered / length) if length > 0.0 else 0.0
    note = (f"coverage: {fraction:.1%} of the {length / 1000.0:.2f} km line lies "
            f"inside the {kind} (measured in EPSG:{epsg}). Anything outside them "
            "carries no data from this source and is not what the answer is "
            f"about.{remedy}")
    return {"fraction": round(fraction, 6), "covered_m": round(covered, 2),
            "length_m": round(length, 2), "of": kind, "epsg": epsg, "note": note}


#: An unlisted suffix is unclassifiable and adopted, never refused: a refusal must not rest on a guess.
_CLASS_BY_SUFFIX: Mapping[str, str] = MappingProxyType({
    ".tif": "raster", ".tiff": "raster", ".vrt": "raster", ".img": "raster",
    ".asc": "raster", ".jp2": "raster",
    ".slf": "mesh", ".sel": "mesh", ".med": "mesh", ".2dm": "mesh",
    ".gr3": "mesh", ".msh": "mesh",
    ".fgb": "vector", ".geojson": "vector", ".json": "vector", ".shp": "vector",
    ".gpkg": "vector", ".kml": "vector", ".gml": "vector"})


def artifact_class(value: Any) -> str | None:
    """``raster`` | ``mesh`` | ``vector`` for a supplied artifact, or ``None``.
    Read off the URI SUFFIX only. ``None`` means unclassifiable and is never
    grounds for a refusal."""
    uri = source_uri(value)
    if isinstance(uri, os.PathLike):
        uri = os.fspath(uri)
    if not isinstance(uri, str):
        return None
    stem = uri.split("?", 1)[0].rstrip("/")
    dot = stem.rfind(".")
    return _CLASS_BY_SUFFIX.get(stem[dot:].lower()) if dot >= 0 else None
