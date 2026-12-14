"""Place and time inputs for source discovery."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from trid3nt.inputs.extent import extent as ingest_extent
from trid3nt.inputs.instant import instant as ingest_instant
from trid3nt.inputs.point import point as ingest_point
from trid3nt.runtime.match import AROUND_PLACE_DEG


async def _place(value: Any) -> tuple[list[float] | None, float | None,
                                      float | None]:
    """The place as the box a source is called with and the point it is ranked against.

    Four numbers, a drawn area or GeoJSON is a box; a point is the ground it stands on, a box a source called by one can answer.
    Nothing given is no place, and the match ranks on class alone."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return (None, None, None)
    if _is_pair(value):
        pt = await ingest_point(value, label="place")
        if pt is None:
            return (None, None, None)
        return ([pt.lon - AROUND_PLACE_DEG, pt.lat - AROUND_PLACE_DEG,
                 pt.lon + AROUND_PLACE_DEG, pt.lat + AROUND_PLACE_DEG],
                pt.lon, pt.lat)
    area = await ingest_extent(value, label="place")
    if area is None:
        return (None, None, None)
    west, south, east, north = (float(v) for v in area.bbox)
    return ([west, south, east, north], (west + east) / 2.0,
            (south + north) / 2.0)


def _is_pair(value: Any) -> bool:
    """Whether the place arrived as a lon/lat pair rather than as an area."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        return False
    return len(value) == 2 and all(isinstance(v, (int, float)) for v in value)


def window_of(value: Any) -> tuple[str, str | None]:
    """The moment a series has to cover, as the instant it opens and closes at.

    One value is a moment; two are a span. Nothing given is the moment now, to the minute."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return (_read("now") or "", None)
    if isinstance(value, Mapping):
        opens = _read(value.get("opens") or value.get("start"))
        return (opens or _read("now") or "",
                _read(value.get("until") or value.get("end")))
    if isinstance(value, (str, bytes)):
        return (_read(value) or "", None)
    if isinstance(value, Sequence):
        stamps = [_read(v) for v in value]
        return (stamps[0] if stamps and stamps[0] else _read("now") or "",
                stamps[1] if len(stamps) > 1 else None)
    return (_read(value) or "", None)


def _read(value: Any) -> str | None:
    """One wire stamp as a UTC instant, or ``None`` where nothing came."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return ingest_instant(value, label="window")
