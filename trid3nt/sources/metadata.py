"""The reader of a layer's metadata sidecar: what its source returned about itself, and the item behind a point.

The sidecar is the JSON the cache wrote beside the data (``LayerURI.metadata_uri``); it is read as it was written and nothing is parsed out of the items.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

logger = logging.getLogger(__name__)

__all__ = ["item_at", "producer", "sidecar"]


def _pointer(layer: Any) -> Any:
    """The sidecar uri a layer, a mapping or a frame carries; a derived layer points back at its source's."""
    attrs = getattr(layer, "attrs", None)
    if isinstance(attrs, Mapping) and attrs.get("metadata_uri"):
        return attrs["metadata_uri"]
    return layer.get("metadata_uri") if isinstance(layer, Mapping) else getattr(layer, "metadata_uri", None)


def sidecar(layer: Any) -> dict[str, Any] | None:
    """The sidecar a layer points at, or ``None`` for a layer that points at none."""
    import json

    from trid3nt.sources.cache import read_object_bytes_s3

    uri = _pointer(layer)
    return json.loads(read_object_bytes_s3(str(uri)).decode("utf-8")) if uri else None


def producer(layer: Any) -> str | None:
    """The source the router recorded as having fetched what a layer points back at, or ``None`` where none is recorded."""
    try:
        held = sidecar(layer)
    except Exception as exc:  # noqa: BLE001 - a sidecar that cannot be read records no producer
        logger.warning("sidecar unreadable, no producer recorded: %s", exc)
        return None
    return str(held["source"]) if held and held.get("source") else None


def item_at(layer: Any, lon: float, lat: float) -> list[dict[str, Any]]:
    """The items behind a lon/lat point, each as the source returned it; ``[]`` where none holds it.

    Where the used tiles overlap the sidecar points at the raster of which one painted each cell and that answers; otherwise the footprints do."""
    from shapely.geometry import Point, shape

    held = sidecar(layer) or {}
    if held.get("item_index"):
        return _painter_of(held, lon, lat)
    point = Point(lon, lat)
    return [item for item, footprint in zip(held.get("items") or [], held.get("footprints") or [])
            if shape(footprint).intersects(point)]


def _painter_of(held: dict[str, Any], lon: float, lat: float) -> list[dict[str, Any]]:
    """The one item the index raster says painted the cell under a lon/lat point; ``[]`` off the grid or where no tile painted."""
    from numpy.ma import masked
    from rasterio.io import MemoryFile
    from rasterio.warp import transform

    from trid3nt.sources.cache import read_object_bytes_s3

    with MemoryFile(read_object_bytes_s3(held["item_index"])) as memory, memory.open() as raster:
        (x,), (y,) = transform("EPSG:4326", raster.crs, [lon], [lat])
        row, col = raster.index(x, y)
        if not (0 <= row < raster.height and 0 <= col < raster.width):
            return []
        code = raster.read(1, window=((row, row + 1), (col, col + 1)), masked=True)[0, 0]
    return [] if code is masked else [held["items"][int(code)]]
