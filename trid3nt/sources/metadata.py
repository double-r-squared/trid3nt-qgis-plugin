"""The reader of a layer's metadata sidecar: what its source returned about itself, and the item behind a point.

The sidecar is the JSON the cache wrote beside the data (``LayerURI.metadata_uri``); it is read as it was written and nothing is parsed out of the items.
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = ["item_at", "sidecar"]


def sidecar(layer: Any) -> dict[str, Any] | None:
    """The sidecar a layer points at, or ``None`` for a layer that points at none."""
    import json

    from trid3nt.sources.cache import read_object_bytes_s3

    uri = layer.get("metadata_uri") if isinstance(layer, Mapping) else getattr(layer, "metadata_uri", None)
    return json.loads(read_object_bytes_s3(str(uri)).decode("utf-8")) if uri else None


def item_at(layer: Any, lon: float, lat: float) -> list[dict[str, Any]]:
    """The items of a layer whose footprint holds a lon/lat point, each as the source returned it; ``[]`` where none does."""
    from shapely.geometry import Point, shape

    held = sidecar(layer) or {}
    point = Point(lon, lat)
    return [item for item, footprint in zip(held.get("items") or [], held.get("footprints") or [])
            if shape(footprint).intersects(point)]
