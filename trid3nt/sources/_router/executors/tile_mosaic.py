"""Tile-mosaic executor: the published tiles over an AOI, read onto one grid.

A row declares where its tiles come from - the record's own ``items`` query, whose
asset links the catalog returns, or a complete global ``grid`` named by a URL
template - and this module windows, reprojects and merges them through the shared
tile mosaic, coarsest cell first. A tile is data only where a published item or grid
cell says so, and one that names a vertical frame other than the record's declared
``vertical_datum`` refuses (``<PREFIX>_DATUM_MISMATCH``); one that names none is the declared frame's."""

# ``ingest.tile_mosaic`` keys: ``grid`` {url_template, tile_deg} (absent: the row's ``items``), ``max_tiles``,
# ``retry_hint`` (text closing every refusal that says no data was found or read - the retry the user may approve,
# which this reader never takes on its own), and ``mask`` {param, equals, keep_at_or_below, empty_message}, which blanks every cell above a value when the
# named param equals ``equals`` and refuses when nothing is left. ``url_template`` fields: ns, ew, lat, lon,
# the tile's north-west corner as letters and absolute whole degrees.

from __future__ import annotations

import logging
import math
from typing import Any

from trid3nt_contracts.source_spec import SourceSpec

from trid3nt.sources.cache import record_item_index, record_item_metadata

from ..errors import router_empty_error, router_input_error, router_upstream_error
from ..._tile_mosaic import DatumMismatch, MosaicEmpty, own_utm, painted_mosaic

logger = logging.getLogger("trid3nt.sources._router.executors.tile_mosaic")

__all__ = ["read", "grid_urls"]

#: The index raster's nodata: no used tile painted the cell.
_NO_ITEM = 65535


def grid_urls(grid: dict[str, Any], bbox: tuple[float, float, float, float]) -> list[str]:
    """The URLs of the complete-grid tiles whose square intersects the AOI."""
    west, south, east, north = bbox
    deg = float(grid["tile_deg"])
    urls: list[str] = []
    row = math.floor(south / deg) * deg
    while row < north:
        column = math.floor(west / deg) * deg
        while column < east:
            lat, lon = row + deg, column
            urls.append(str(grid["url_template"]).format(
                ns="N" if lat >= 0 else "S", ew="W" if lon < 0 else "E",
                lat=abs(int(round(lat))), lon=abs(int(round(lon)))))
            column += deg
        row += deg
    return urls


def _unread(cfg: dict[str, Any], message: str) -> str:
    hint = cfg.get("retry_hint")
    return f"{message}. {hint}" if hint else message


def _items(spec: SourceSpec, cfg: dict[str, Any],
           bbox: tuple[float, float, float, float]) -> list[tuple[str, Any, Any]]:
    """``(url, footprint, raw item)`` of every published item that reaches the AOI."""
    from shapely.geometry import box

    from trid3nt.sources.catalog import cached_items

    try:
        geometries, _, links, raw = cached_items(spec, bbox)
    except Exception as exc:  # noqa: BLE001 -- an unlistable collection must not read as a gap
        raise router_upstream_error(
            spec.error_code_prefix, _unread(cfg, f"could not read the item list of {spec.name}: {exc}")) from exc
    area = box(*bbox)
    return [(str(link), geometry, item) for geometry, link, item in zip(geometries, links, raw)
            if link and geometry.intersects(area)]


def _blank_above(spec: SourceSpec, rule: dict[str, Any], params: dict[str, Any], grid: Any,
                 bbox: tuple[float, ...]) -> Any:
    import numpy as np

    if params.get(rule["param"]) != rule["equals"]:
        return grid
    grid = np.where(grid <= float(rule["keep_at_or_below"]), grid, np.float32("nan")).astype(grid.dtype)
    if not np.isfinite(grid).any():
        raise router_empty_error(
            spec.error_code_prefix, str(rule["empty_message"]).format(bbox=bbox), spec.empty_error_suffix)
    return grid


def _record_overlap(items: list[tuple[str, Any, Any]], painted: list[bool], winner: Any, transform: Any, crs: str,
                    bbox: tuple[float, ...]) -> None:
    """Where the used tiles overlap inside the AOI, record the raster of which one painted each cell; tiles that never overlap record none."""
    import numpy as np
    from shapely.geometry import box

    from trid3nt.cog import array_to_cog_bytes

    area = box(*bbox)
    used = [geometry for (_, geometry, _), ok in zip(items, painted) if ok]
    if not any(a.intersection(b).intersection(area).area > 0 for i, a in enumerate(used) for b in used[i + 1:]):
        return
    position = np.cumsum(painted) - 1
    index = np.where(winner >= 0, position[np.maximum(winner, 0)], _NO_ITEM)
    record_item_index(array_to_cog_bytes(index, transform, crs, nodata=_NO_ITEM, dtype="uint16"))


def read(spec: SourceSpec, params: dict[str, Any]) -> tuple[Any, Any, Any]:
    """AOI -> the declared tiles -> one merged grid as ``(array, transform, crs)``."""
    cfg = (spec.ingest or {})["tile_mosaic"]
    bbox = tuple(float(v) for v in params["bbox"])
    target_crs = str(params.get("target_crs") or own_utm(bbox)).strip()

    items = [] if "grid" in cfg else _items(spec, cfg, bbox)
    urls = grid_urls(cfg["grid"], bbox) if "grid" in cfg else [url for url, _, _ in items]
    if not urls:
        raise router_empty_error(
            spec.error_code_prefix,
            _unread(cfg, f"{spec.name} publishes no tile that intersects {bbox!r}"), spec.empty_error_suffix)
    if len(urls) > int(cfg["max_tiles"]):
        raise router_input_error(
            spec.error_code_prefix,
            f"AOI {bbox!r} intersects {len(urls)} {spec.name} tiles, past the {cfg['max_tiles']}-tile "
            "ceiling this row serves; narrow the bbox", spec.input_error_suffix)
    try:
        grid, transform, crs, painted, winner = painted_mosaic(
            [f"/vsicurl/{url}" for url in urls], target_crs, bbox, source=spec.name, datum=spec.vertical_datum)
    except DatumMismatch as exc:
        raise router_input_error(spec.error_code_prefix, str(exc), "DATUM_MISMATCH") from exc
    except MosaicEmpty as exc:
        raise router_empty_error(
            spec.error_code_prefix,
            _unread(cfg, f"the {spec.name} tiles over {bbox!r} painted no cell of it: {exc}"),
            spec.empty_error_suffix) from exc
    logger.info("%s: %d/%d tiles painted over %s", spec.name, sum(painted), len(urls), bbox)
    if items:
        used = [item for item, ok in zip(items, painted) if ok]
        record_item_metadata([raw for _, _, raw in used], [geometry for _, geometry, _ in used])
        _record_overlap(items, painted, winner, transform, crs, bbox)
    if "mask" in cfg:
        grid = _blank_above(spec, cfg["mask"], params, grid, bbox)
    return grid, transform, crs
