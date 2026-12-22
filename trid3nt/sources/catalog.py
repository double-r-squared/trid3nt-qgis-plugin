"""Spatial index of the coverage declared by sources."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from pathlib import Path

import duckdb
import geopandas as gpd
from shapely.geometry import Polygon, box, shape
from shapely.ops import unary_union

from trid3nt.sources._router.registration import declared_specs
from trid3nt.sources._router.spec import compose_specs_from_tree
from trid3nt.errors import DeclarativeError


logger = logging.getLogger(__name__)


class SpatialExtensionError(DeclarativeError):
    """DuckDB's spatial extension is unavailable."""

    error_code = "DUCKDB_SPATIAL_UNAVAILABLE"


def _connection():
    connection = duckdb.connect()
    try:
        try:
            connection.execute("LOAD spatial")
        except duckdb.Error:
            connection.execute("INSTALL spatial")
            connection.execute("LOAD spatial")
    except duckdb.Error as exc:
        connection.close()
        raise SpatialExtensionError("DuckDB spatial extension could not be loaded") from exc
    return connection


def entry_key(coverage) -> str:
    """A stable identity for a loaded type entry."""
    payload = json.dumps(coverage.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def index(*, root: Path | None = None, cache_dir: Path | None = None) -> Path:
    """Build a GeoParquet index keyed by the loaded declarations."""
    specs = compose_specs_from_tree(root) if root is not None else declared_specs()
    rows = []
    key_rows = []
    for name, spec in specs.items():
        output = spec.output
        if hasattr(spec, "model_dump"):
            key_rows.append((name, spec.model_dump(mode="json")))
        shape = "raster" if output.layer_type == "raster" else (output.style or {}).get("geometry", "")
        for row in spec.coverage:
            key = entry_key(row)
            if not hasattr(spec, "model_dump"):
                key_rows.append((name, shape, key))
            rings = row.extent.rings
            footprint = unary_union([Polygon(ring) for ring in rings]) if rings else None
            rows.append({"id": name, "entry_key": key, "data_type": row.data_class, "shape": shape,
                         "resolution_m": row.resolution_m, "footprint": footprint,
                         "item_spec": spec.model_dump_json() if getattr(spec, "items", None) else None})
    digest = hashlib.sha256(json.dumps(key_rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    cache = Path(cache_dir) if cache_dir is not None else Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "trid3nt" / "catalog"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{digest}.parquet"
    if not target.exists():
        frame = gpd.GeoDataFrame(rows, columns=["id", "entry_key", "data_type", "shape", "resolution_m", "footprint", "item_spec"], geometry="footprint", crs="EPSG:4326")
        frame.to_parquet(target, index=False)
    return target


def search(aoi, data_type: str, geometry: str = "", *, table: Path | None = None,
           candidates=None) -> list[dict]:
    """Return matching rows ordered by their share of the AOI, undisclosed last."""
    area = box(*aoi) if not hasattr(aoi, "wkt") else aoi
    if area.is_empty or area.area <= 0:
        raise ValueError("AOI must have positive area")
    path = table or (index() if candidates is None else None)
    sql = """
        WITH a AS (SELECT ST_Transform(ST_GeomFromText(?), 'EPSG:4326', 'EPSG:6933', always_xy := true) AS g),
        matches AS (
            SELECT id, entry_key, data_type, shape, resolution_m, item_spec,
                CASE WHEN footprint IS NULL THEN NULL ELSE
                  ST_Area(ST_Intersection(ST_Transform(footprint, 'EPSG:4326', 'EPSG:6933', always_xy := true), a.g)) / ST_Area(a.g)
                END AS fraction
            FROM source CROSS JOIN a
            WHERE data_type = ? AND (? = '' OR shape = ?)
        ) SELECT * FROM matches ORDER BY fraction DESC NULLS LAST
    """
    with _connection() as connection:
        if candidates is None:
            sql = sql.replace("FROM source CROSS JOIN a", "FROM read_parquet(?) source CROSS JOIN a")
        else:
            values = []
            specs = declared_specs()
            for name, coverage in candidates:
                rings = coverage.extent.rings
                footprint = unary_union([Polygon(ring) for ring in rings]) if rings else None
                values.append((name, entry_key(coverage), coverage.data_class, "", coverage.resolution_m,
                               None if footprint is None else footprint.wkb,
                               specs[name].model_dump_json() if name in specs and getattr(specs[name], "items", None) else None))
            connection.execute("CREATE TEMP TABLE candidate_rows (id VARCHAR, entry_key VARCHAR, data_type VARCHAR, shape VARCHAR, resolution_m DOUBLE, wkb BLOB, item_spec VARCHAR)")
            if values:
                connection.executemany("INSERT INTO candidate_rows VALUES (?, ?, ?, ?, ?, ?, ?)", values)
            connection.execute("CREATE TEMP VIEW source AS SELECT id, entry_key, data_type, shape, resolution_m, ST_GeomFromWKB(wkb) AS footprint, item_spec FROM candidate_rows")
        args = [area.wkt] + ([str(path)] if candidates is None else []) + [data_type, geometry, geometry]
        result = connection.execute(sql, args)
        names = [column[0] for column in result.description]
        rows = [dict(zip(names, row)) for row in result.fetchall()]
        for row in rows:
            raw = row.pop("item_spec")
            if not raw:
                if row["fraction"] != 0:
                    row["fraction"] = None
                    row["coverage_reason"] = "no item footprint"
                continue
            if row["fraction"] == 0:
                continue
            from trid3nt_contracts.source_spec import SourceSpec
            spec = SourceSpec.model_validate_json(raw)
            try:
                items = cached_items(spec, area.bounds)
                geometries, dates = items[:2]
                latest = max((date for geometry, date in (dates or []) if geometry.intersects(area)),
                             key=_date_order, default=None)
                footprint = unary_union([geometry for geometry in geometries if geometry.intersects(area)])
                row["fraction"] = connection.execute(
                    "SELECT ST_Area(ST_Intersection(ST_Transform(ST_GeomFromText(?), 'EPSG:4326', 'EPSG:6933', always_xy := true), ST_Transform(ST_GeomFromText(?), 'EPSG:4326', 'EPSG:6933', always_xy := true))) / ST_Area(ST_Transform(ST_GeomFromText(?), 'EPSG:4326', 'EPSG:6933', always_xy := true))",
                    [footprint.wkt, area.wkt, area.wkt]).fetchone()[0]
                row["latest"] = latest
                if spec.items.resolution_m_field and len(items) == 4:
                    cells = [_metres(item.get(spec.items.resolution_m_field))
                             for geometry, item in zip(geometries, items[3]) if geometry.intersects(area)]
                    # The mosaic takes the finest native cell of its tiles.
                    if cells and None not in cells:
                        row["resolution_m"] = min(cells)
            except Exception as exc:
                logger.warning("%s item query failed: %s", spec.name, exc)
                row["fraction"] = None
                row["coverage_error"] = str(exc)
        return sorted(rows, key=lambda r: (r["fraction"] is None, -(r["fraction"] or 0)))


def _metres(value):
    try:
        cell = float(str(value).strip().removesuffix("m"))
    except ValueError:
        return None
    return cell if math.isfinite(cell) and cell > 0 else None


def _query_items(spec, bounds):
    import requests

    url = str(spec.endpoints[spec.items.endpoint].url)
    if spec.items.format == "arcgis-image":
        return _query_image_items(spec, bounds, url)
    if spec.items.format == "stac":
        return _query_stac(spec, bounds, url)
    if spec.items.format == "tnm":
        return _query_tnm(spec, bounds, url)
    if spec.items.format == "urllist":
        return _query_urllist(spec, bounds, url)
    if spec.items.format == "geopackage":
        return _query_geopackage(spec, bounds, url)
    params = {"f": "geojson", "where": "1=1",
              "geometry": ",".join(str(x) for x in bounds),
              "geometryType": "esriGeometryEnvelope", "inSR": "4326", "outSR": "4326",
              "spatialRel": "esriSpatialRelIntersects", "returnGeometry": "true",
              "outFields": "*", "resultRecordCount": 2000}
    geometries, dates, links, raw = [], [], [], []
    offset = 0
    while True:
        response = requests.get(url, params={**params, "resultOffset": offset}, timeout=60)
        response.raise_for_status()
        payload = response.json()
        if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
            raise ValueError(str(payload))
        features = payload["features"]
        for feature in features:
            geometry = shape(feature["geometry"])
            if geometry.geom_type not in ("Polygon", "MultiPolygon"):
                raise ValueError(f"item has {geometry.geom_type} geometry")
            geometries.append(geometry)
            raw.append(feature)
            if spec.items.link_field:
                links.append(feature.get("properties", {}).get(spec.items.link_field))
            date = feature.get("properties", {}).get(spec.items.datetime_field)
            if date is not None:
                dates.append((geometry, date))
        if not features and payload.get("exceededTransferLimit"):
            raise ValueError("item query returned an empty continuation page")
        offset += len(features)
        if not payload.get("exceededTransferLimit") and len(features) < 2000:
            return geometries, dates, links, raw


_item_cache = {}

def cached_items(spec, bounds):
    """``(footprints, dates, links, raw)`` of the items over ``bounds``; ``raw`` holds each item exactly as the query returned it."""
    from trid3nt.sources.cache import ttl_bucket_vintage

    ttl = spec.cache.ttl_class
    key = (spec.name, spec.model_dump_json(), tuple(bounds), ttl_bucket_vintage(ttl))
    if ttl != "live-no-cache" and key in _item_cache:
        value = _item_cache[key]
    else:
        try:
            value = _query_items(spec, bounds)
        except Exception as exc:
            value = exc
        if ttl != "live-no-cache":
            _item_cache[key] = value
    if isinstance(value, Exception):
        raise value
    return value


def _query_stac(spec, bounds, url):
    from urllib.parse import urljoin, urlsplit
    import requests

    params = {"bbox": ",".join(str(x) for x in bounds), "limit": 100}
    if spec.items.collections:
        params["collections"] = ",".join(spec.items.collections)
    geometries, dates, links, raw = [], [], [], []
    origin = urlsplit(url).netloc
    method, body = "GET", None
    seen = set()
    while True:
        key = (method, url, json.dumps([params, body], sort_keys=True))
        if key in seen:
            raise ValueError("STAC pagination repeated a request")
        seen.add(key)
        response = (requests.get(url, params=params, timeout=60) if method == "GET"
                    else requests.post(url, json=body, timeout=60))
        response.raise_for_status()
        payload = response.json()
        if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
            raise ValueError(str(payload))
        for feature in payload["features"]:
            geometry = shape(feature["geometry"])
            if geometry.geom_type not in ("Polygon", "MultiPolygon"):
                raise ValueError(f"item has {geometry.geom_type} geometry")
            geometries.append(geometry)
            raw.append(feature)
            links.append(next((asset["href"] for asset in (feature.get("assets") or {}).values()
                               if isinstance(asset, dict) and str(asset.get("href", "")).lower().endswith((".tif", ".tiff"))), None))
            date = feature.get("properties", {}).get(spec.items.datetime_field or "datetime")
            if date is not None:
                dates.append((geometry, date))
        next_link = next((link for link in payload.get("links", []) if link.get("rel") == "next"), None)
        if next_link is None:
            return geometries, dates, links, raw
        method = next_link.get("method", "GET").upper()
        if method not in ("GET", "POST"):
            raise ValueError(f"unsupported STAC next method: {method}")
        body = next_link.get("body")
        url = urljoin(url, next_link["href"])
        if urlsplit(url).netloc != origin:
            raise ValueError("STAC next link changes upstream")
        params = None


def _date_order(value):
    from datetime import datetime, timezone

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).timestamp()
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        if len(value) != 10:
            raise ValueError(f"item datetime has no timezone: {value}")
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _query_urllist(spec, bounds, url):
    """The published tile list, one raster URL per line; each tile's footprint is the square its filename names by its north-west corner."""
    import re
    import requests

    items = spec.items
    pattern = re.compile(items.name_pattern, re.IGNORECASE)
    response = requests.get(url, timeout=60)
    response.raise_for_status()
    area = box(*bounds)
    geometries, links, raw = [], [], []
    seen = 0
    for line in response.text.splitlines():
        link = line.strip()
        if not link.lower().endswith((".tif", ".tiff")):
            continue
        seen += 1
        found = pattern.search(link)
        if found is None:
            raise ValueError(f"tile {link} names no corner under {items.name_pattern}")
        mark = re.compile(re.escape(items.name_decimal), re.IGNORECASE)
        north, west = (float(mark.sub(".", found[axis])) for axis in ("lat", "lon"))
        north, west = (-north if found["ns"].lower() == "s" else north), (-west if found["ew"].lower() == "w" else west)
        footprint = box(west, north - items.tile_deg, west + items.tile_deg, north)
        if footprint.intersects(area):
            geometries.append(footprint)
            links.append(link)
            raw.append({"url": link})
    if not seen:
        raise ValueError(f"the tile list {url} holds no raster URL")
    return geometries, [], links, raw


def _query_geopackage(spec, bounds, url):
    """The newest GeoPackage under the endpoint's prefix is the tile scheme; a row with no link is a tile defined and not delivered, which is not data."""
    import json
    import xml.etree.ElementTree as ET
    from urllib.parse import urlsplit
    import requests

    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}/"
    params = {"list-type": "2", "prefix": parts.path.lstrip("/")}
    keys, seen = [], set()
    while True:
        listing = requests.get(root, params=params, timeout=60)
        listing.raise_for_status()
        document = ET.fromstring(listing.content)
        keys.extend(key.text for key in document.iterfind(".//{*}Key") if key.text and key.text.lower().endswith(".gpkg"))
        if (document.findtext("{*}IsTruncated") or "").lower() != "true":
            break
        token = document.findtext("{*}NextContinuationToken")
        if not token or token in seen:
            raise ValueError(f"the truncated listing of {url} has no new continuation token")
        seen.add(token)
        params = {**params, "continuation-token": token}
    if not keys:
        raise ValueError(f"no GeoPackage under {url}")
    frame = gpd.read_file(f"/vsicurl/{root}{max(keys)}", bbox=tuple(bounds))
    area = box(*bounds)
    field = spec.items.link_field
    geometries, dates, links, raw = [], [], [], []
    for _, row in frame.iterrows():
        link, geometry = row.get(field), row.get("geometry")
        if not link or geometry is None or geometry.is_empty or not geometry.intersects(area):
            continue
        geometries.append(geometry)
        links.append(str(link))
        raw.append(json.loads(row.drop("geometry").to_json(date_format="iso", default_handler=str)))
        date = row.get(spec.items.datetime_field) if spec.items.datetime_field else None
        if date is not None and str(date) not in ("", "NaT", "None"):
            dates.append((geometry, str(date)))
    return geometries, dates, links, raw


def _query_tnm(spec, bounds, url):
    from urllib.parse import urljoin
    import math
    import requests

    if not spec.items.dataset:
        raise ValueError("TNM item query has no dataset")
    endpoint = urljoin(url, "/api/v1/products")
    params = {"datasets": spec.items.dataset, "bbox": ",".join(str(x) for x in bounds), "max": 500, "outputFormat": "JSON"}
    geometries, dates, links, raw = [], [], [], []
    offset = 0
    while True:
        response = requests.get(endpoint, params={**params, "offset": offset}, timeout=60)
        response.raise_for_status()
        payload = response.json()
        items, total = payload.get("items"), payload.get("total")
        if not isinstance(items, list) or not isinstance(total, int) or total < 0:
            raise ValueError(str(payload))
        for item in items:
            bounds = item["boundingBox"]
            west, south, east, north = (float(bounds[key]) for key in ("minX", "minY", "maxX", "maxY"))
            if not (all(math.isfinite(value) for value in (west, south, east, north))
                    and -180 <= west < east <= 180 and -90 <= south < north <= 90):
                raise ValueError(f"TNM item has invalid bounding box: {bounds}")
            footprint = box(west, south, east, north)
            geometries.append(footprint)
            raw.append(item)
            links.append(item.get("downloadURL"))
            date = item.get(spec.items.datetime_field)
            if date is not None:
                dates.append((footprint, date))
        offset += len(items)
        if offset >= total:
            return geometries, dates, links, raw
        if not items:
            raise ValueError(f"TNM item query stopped at {offset} of {total}")


def _esri_polygon(rings):
    from shapely.geometry import LinearRing

    shells, holes = [], []
    for ring in rings:
        line = LinearRing(ring)
        polygon = Polygon(line)
        if not polygon.is_valid or polygon.is_empty:
            raise ValueError("ImageServer item has an invalid ring")
        (holes if line.is_ccw else shells).append(polygon)
    if not shells:
        raise ValueError("ImageServer item has no exterior ring")
    assigned = [[] for _ in shells]
    for hole in holes:
        containers = [index for index, shell in enumerate(shells) if shell.covers(hole)]
        if not containers:
            raise ValueError("ImageServer item has an uncontained interior ring")
        parent = min(containers, key=lambda index: shells[index].area)
        assigned[parent].append(list(hole.exterior.coords))
    polygons = [Polygon(shell.exterior.coords, inner) for shell, inner in zip(shells, assigned)]
    if any(not polygon.is_valid for polygon in polygons):
        raise ValueError("ImageServer item has invalid polygon topology")
    return unary_union(polygons)


def _query_image_items(spec, bounds, url):
    import requests

    image = spec.ingest["imageserver"]
    mosaic = image.get("export_query", {}).get("mosaicRule")
    rule = json.loads(mosaic) if isinstance(mosaic, str) else (mosaic or {})
    endpoint = f"{url.rstrip('/')}/{image['service']}/ImageServer/query"
    params = {"f": "json", "where": rule.get("where", "1=1"),
              "geometry": ",".join(str(value) for value in bounds),
              "geometryType": "esriGeometryEnvelope", "inSR": "4326", "outSR": "4326",
              "spatialRel": "esriSpatialRelIntersects", "returnGeometry": "true",
              "outFields": "*", "resultRecordCount": 2000}
    geometries, dates, raw = [], [], []
    offset = 0
    while True:
        response = requests.get(endpoint, params={**params, "resultOffset": offset}, timeout=60)
        response.raise_for_status()
        payload = response.json()
        features = payload.get("features")
        if not isinstance(features, list):
            raise ValueError(str(payload))
        for feature in features:
            geometry = _esri_polygon(feature["geometry"]["rings"])
            geometries.append(geometry)
            raw.append(feature)
            date = (feature.get("attributes") or {}).get(spec.items.datetime_field)
            if date is not None:
                dates.append((geometry, date))
        if not features and payload.get("exceededTransferLimit"):
            raise ValueError("item query returned an empty continuation page")
        offset += len(features)
        if not payload.get("exceededTransferLimit") and len(features) < 2000:
            return geometries, dates, [], raw
