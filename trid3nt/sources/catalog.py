"""Spatial index of the coverage declared by sources."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import duckdb
import geopandas as gpd
import yaml
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from trid3nt.sources.declared import source_rows


class SpatialExtensionError(RuntimeError):
    """DuckDB's spatial extension is unavailable."""


def _connection():
    connection = duckdb.connect()
    try:
        connection.execute("LOAD spatial")
    except duckdb.Error as exc:
        connection.close()
        raise SpatialExtensionError("DuckDB spatial extension could not be loaded") from exc
    return connection


def index(*, root: Path | None = None, cache_dir: Path | None = None) -> Path:
    """Build a GeoParquet index keyed by the bytes of the declarations."""
    paths = source_rows(root)
    digest = hashlib.sha256()
    for name, path in paths.items():
        digest.update(name.encode())
        digest.update(path.read_bytes())
    cache = Path(cache_dir) if cache_dir is not None else Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "trid3nt" / "catalog"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{digest.hexdigest()}.parquet"
    if target.exists():
        return target
    rows = []
    for name, path in paths.items():
        raw = yaml.safe_load(path.read_text()) or {}
        output = raw.get("output") or {}
        shape = "raster" if output.get("layer_type") == "raster" else (output.get("style") or {}).get("geometry", "")
        for row in raw.get("coverage") or []:
            rings = (row.get("extent") or {}).get("rings") or []
            footprint = unary_union([Polygon(ring) for ring in rings]) if rings else None
            rows.append({"id": name, "data_type": row.get("data_class"), "shape": shape,
                         "resolution_m": row.get("resolution_m"), "footprint": footprint})
    frame = gpd.GeoDataFrame(rows, columns=["id", "data_type", "shape", "resolution_m", "footprint"], geometry="footprint", crs="EPSG:4326")
    frame.to_parquet(target, index=False)
    return target


def search(aoi, data_type: str, geometry: str = "", *, table: Path | None = None) -> list[dict]:
    """Return matching rows ordered by their share of the AOI, undisclosed last."""
    area = box(*aoi) if not hasattr(aoi, "wkt") else aoi
    if area.is_empty or area.area <= 0:
        raise ValueError("AOI must have positive area")
    path = table or index()
    sql = """
        WITH a AS (SELECT ST_Transform(ST_GeomFromText(?), 'EPSG:4326', 'EPSG:6933', always_xy := true) AS g),
        matches AS (
            SELECT id, data_type, shape, resolution_m,
                CASE WHEN footprint IS NULL THEN NULL ELSE
                  ST_Area(ST_Intersection(ST_Transform(footprint, 'EPSG:4326', 'EPSG:6933', always_xy := true), a.g)) / ST_Area(a.g)
                END AS fraction
            FROM read_parquet(?) CROSS JOIN a
            WHERE data_type = ? AND (? = '' OR shape = ?)
        ) SELECT * FROM matches ORDER BY fraction DESC NULLS LAST
    """
    with _connection() as connection:
        result = connection.execute(sql, [area.wkt, str(path), data_type, geometry, geometry])
        names = [column[0] for column in result.description]
        return [dict(zip(names, row)) for row in result.fetchall()]
