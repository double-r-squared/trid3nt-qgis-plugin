"""Spatial index of the coverage declared by sources."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import duckdb
import geopandas as gpd
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from trid3nt.sources._router.registration import declared_specs
from trid3nt.sources._router.spec import compose_specs_from_tree
from trid3nt.errors import DeclarativeError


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
                         "resolution_m": row.resolution_m, "footprint": footprint})
    digest = hashlib.sha256(json.dumps(key_rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    cache = Path(cache_dir) if cache_dir is not None else Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "trid3nt" / "catalog"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{digest}.parquet"
    if not target.exists():
        frame = gpd.GeoDataFrame(rows, columns=["id", "entry_key", "data_type", "shape", "resolution_m", "footprint"], geometry="footprint", crs="EPSG:4326")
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
            SELECT id, entry_key, data_type, shape, resolution_m,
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
            for name, coverage in candidates:
                rings = coverage.extent.rings
                footprint = unary_union([Polygon(ring) for ring in rings]) if rings else None
                values.append((name, entry_key(coverage), coverage.data_class, "", coverage.resolution_m,
                               None if footprint is None else footprint.wkb))
            connection.execute("CREATE TEMP TABLE candidate_rows (id VARCHAR, entry_key VARCHAR, data_type VARCHAR, shape VARCHAR, resolution_m DOUBLE, wkb BLOB)")
            if values:
                connection.executemany("INSERT INTO candidate_rows VALUES (?, ?, ?, ?, ?, ?)", values)
            connection.execute("CREATE TEMP VIEW source AS SELECT id, entry_key, data_type, shape, resolution_m, ST_GeomFromWKB(wkb) AS footprint FROM candidate_rows")
        args = [area.wkt] + ([str(path)] if candidates is None else []) + [data_type, geometry, geometry]
        result = connection.execute(sql, args)
        names = [column[0] for column in result.description]
        return [dict(zip(names, row)) for row in result.fetchall()]
