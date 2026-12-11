"""The offset between two vertical frames at a point, measured where it is asked for.

Two geodetic frames are answered from PROJ's grids where they cover the point, with no request. Tidal frames, Great Lakes
frames and a point the grids do not cover go to NOAA VDatum, which couples each vertical frame to the horizontal frame and
the geoid model it is served under: a mismatched pairing is answered with a number that reads plausible and is not the offset,
so each pairing is PINNED, never searched. A geodetic-by-tidal pair VDatum refuses falls back to a CO-OPS station tie.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any

from trid3nt.sources import _proj_grids

from .vertical_datum import DatumError, Offset

logger = logging.getLogger(__name__)

__all__ = ["FRAMES", "datum_offset", "served_frames"]

_VDATUM_URL = "https://vdatum.noaa.gov/vdatumweb/api/convert"

#: What VDatum serves each vertical frame under: its horizontal frame and its geoid model. A pairing the service does not
#: couple is answered with an ELLIPSOID height rather than a refusal - NGVD29 asked for under NAD83_2011 comes back tens of
#: metres off - so a frame is only offered here with the pairing it was verified under.
FRAMES: dict[str, tuple[str, str]] = {
    "NAVD88": ("NAD83_2011", "geoid18"),
    "NGVD29": ("NAD27", "geoid18"),
    "EGM2008": ("WGS84_G1674", "egm2008"),
    "MLLW": ("NAD83_2011", "geoid18"),
    "MLW": ("NAD83_2011", "geoid18"),
    "MTL": ("NAD83_2011", "geoid18"),
    "LMSL": ("NAD83_2011", "geoid18"),
    "MHW": ("NAD83_2011", "geoid18"),
    "MHHW": ("NAD83_2011", "geoid18"),
    "IGLD85": ("NAD83_2011", "geoid18"),
    "LWD_IGLD85": ("NAD83_2011", "geoid18"),
}

#: The frames the local PROJ grids convert between; a pair with any other frame is VDatum's.
_GEODETIC = frozenset({"NAVD88", "NGVD29", "EGM2008"})

#: The frames VDatum serves off a TIDAL grid rather than off a geoid model. A region may demand its own horizontal frame for
#: these and for no other.
_TIDAL = frozenset({"MLLW", "MLW", "MTL", "LMSL", "MHW", "MHHW"})

#: What a REGION demands of a tidal frame's horizontal frame: the west-coast and West Gulf Coast tidal grids are published on
#: IGS14 and the service refuses the pairing in its own words whichever side of the conversion the tidal frame sits on.
_TIDAL_HORIZONTAL: dict[str, str] = {"westcoast": "IGS14", "wgom": "IGS14"}

#: What VDatum writes where a grid does not reach the point: a value in a successful response, not an error.
_NO_COVERAGE = -999999.0

#: The ground each VDatum region's grids are published over, as coarse boxes, MOST SPECIFIC FIRST: a tidal coast and an island
#: each stand ahead of the inland grid that spans them. A box is a region's coarse reach and not its grid - which point inside
#: one is covered is the service's own answer, which it gives as its sentinel.
_REGION_BOXES: tuple[tuple[str, tuple[tuple[float, float, float, float], ...]], ...] = (
    ("as", ((-171.5, -15.2, -168.0, -13.8),)),
    ("gcnmi", ((144.0, 13.0, 146.5, 21.0),)),
    ("hi", ((-161.0, 18.0, -154.0, 23.0),)),
    ("prvi", ((-68.5, 17.0, -64.0, 19.0),)),
    ("sgi", ((-170.0, 56.4, -169.3, 56.7),)),
    ("spi", ((-170.6, 57.0, -170.0, 57.4),)),
    ("sli", ((-172.0, 62.8, -167.8, 64.0),)),
    ("seak", ((-141.0, 54.0, -130.0, 60.5),)),
    ("ak", ((-180.0, 51.0, -129.0, 72.0),)),
    ("westcoast", ((-130.0, 36.0, -121.0, 49.5), (-123.0, 32.3, -117.0, 36.5))),
    ("chesapeak_delaware", ((-77.5, 36.5, -74.5, 40.3),)),
    ("wgom", ((-97.8, 25.8, -88.0, 30.7),)),
    ("contiguous", ((-125.0, 24.0, -66.5, 49.5),)),
)


def served_frames() -> tuple[str, ...]:
    """The frames an offset is measured between, as lower-case names."""
    return tuple(name.lower() for name in FRAMES)


def _refuse(code: str, message: str, *, retryable: bool = False) -> DatumError:
    error = DatumError(code, message)
    error.retryable = retryable
    return error


def _frame(named: Any, key: str) -> str:
    name = str(named or "").strip().upper()
    if name not in FRAMES:
        raise _refuse(
            "DATUM_FRAME_UNSERVED",
            f"{key}={named!r} is not a vertical frame an offset is measured between (known: {sorted(FRAMES)}). A local project "
            "datum - a river datum, a district's station datum - is not one of NOAA VDatum's frames; its offset is published "
            "on the survey that uses it.")
    return name


def _region(lon: float, lat: float) -> str:
    """The VDatum region whose grids stand over this point, or a refusal: the service serves no lookup from a point to its region."""
    for name, boxes in _REGION_BOXES:
        if any(west <= lon <= east and south <= lat <= north for west, south, east, north in boxes):
            return name
    raise _refuse(
        "DATUM_NO_REGION",
        f"no NOAA VDatum region stands over ({lon}, {lat}): the service covers the US and its territories only "
        f"({', '.join(n for n, _ in _REGION_BOXES)}), and an offset between two vertical frames outside them is not "
        f"published; {_served_note(lon, lat)}.")


def _horizontal(region: str, frame: str) -> str:
    demanded = _TIDAL_HORIZONTAL.get(region)
    return demanded if demanded is not None and frame in _TIDAL else FRAMES[frame][0]


@lru_cache(maxsize=256)
def _local(source: str, target: str, lon: float, lat: float) -> tuple[float, list[str]] | None:
    """The PROJ-grid offset and the grid files it read, or ``None`` where no grid covers the point."""
    try:
        return (float(_proj_grids.geodetic_offset(source, target, lon, lat)),
                _proj_grids.grids_used(source, target, lon, lat))
    except _proj_grids.NoGridCoverage:
        return None
    except _proj_grids.DatumGridUnavailable as exc:
        raise _refuse("DATUM_GRIDS_UNAVAILABLE", str(exc), retryable=True) from exc


def _served_note(lon: float, lat: float) -> str:
    """What the local grids convert between at this point, for a refusal to name alongside VDatum's."""
    pairs = _proj_grids.served_pairs(lon, lat)
    if pairs is None:
        return "the local PROJ grids could not be checked at this point"
    if not pairs:
        return "the local PROJ grids convert no pair of NGVD29, NAVD88 and EGM2008 at this point"
    return "the local PROJ grids at this point convert " + ", ".join(f"{a} <-> {b}" for a, b in pairs)


def _asked(source: str, target: str, lon: float, lat: float) -> dict[str, Any]:
    """The one conversion request: a zero height on the source frame at the point, on the region's grids; the height that comes back is the offset."""
    region = _region(lon, lat)
    return {"s_x": f"{lon:.7f}", "s_y": f"{lat:.7f}", "s_z": "0.0", "region": region,
            "s_coor": "geo", "s_h_frame": _horizontal(region, source), "s_v_frame": source,
            "s_v_geoid": FRAMES[source][1], "s_v_unit": "m",
            "t_coor": "geo", "t_h_frame": _horizontal(region, target), "t_v_frame": target,
            "t_v_geoid": FRAMES[target][1], "t_v_unit": "m"}


def _answer(request: dict[str, Any]) -> dict[str, Any]:
    from trid3nt.sources._router.transport import TransportError, get_bytes, get_client

    try:
        body, _ct, _url = get_bytes(get_client(), _VDATUM_URL, params=request)
        answer = json.loads(body.decode("utf-8"))
    except TransportError as exc:
        raise _refuse("DATUM_OFFSET_UPSTREAM", f"NOAA VDatum could not be reached: {exc}", retryable=True) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _refuse("DATUM_OFFSET_UPSTREAM", f"NOAA VDatum returned non-JSON: {exc}", retryable=True) from exc
    if not isinstance(answer, dict):
        raise _refuse("DATUM_OFFSET_UPSTREAM", f"NOAA VDatum's answer is not a record: {type(answer).__name__}", retryable=True)
    return answer


def _tie(lon: float, lat: float, source: str, target: str) -> dict[str, Any]:
    """The station tie a refused geodetic-by-tidal pair falls back to, with the stations the search checked; ``{}`` where none applies."""
    from trid3nt.sources._router.hooks import station_tie
    from trid3nt.sources._router.registration import get_spec

    return station_tie.tie_for_offset(
        get_spec("fetch_noaa_coops_datums"), {"point": [lon, lat], "from_frame": source, "to_frame": target})


def _tidal_of(source: str, target: str) -> str:
    return source if source in _TIDAL else target if target in _TIDAL else ""


def _seam_to_navd88(frame: str, lon: float, lat: float) -> tuple[float, list[str]]:
    """The local grids' step from ``frame`` to NAVD88 at the point and the grid files read; the tie alone is not the conversion."""
    if frame == "NAVD88":
        return 0.0, []
    found = _local(frame, "NAVD88", lon, lat)
    if found is None:
        raise _refuse(
            "DATUM_OFFSET_NOT_PUBLISHED",
            f"a NOAA CO-OPS station tie reaches ({lon}, {lat}), but the local PROJ grids do not convert {frame} -> NAVD88 "
            f"there, so the step the tie needs is not published; {_served_note(lon, lat)}.")
    return found


def _from_tie(tie: Any, source: str, target: str, lon: float, lat: float) -> Offset | None:
    """The station-tie offset for a pair VDatum refused: the grids' step to NAVD88 composed with the station's published NAVD88 and tidal heights."""
    if not isinstance(tie, dict):
        return None
    if source in _GEODETIC and target in _TIDAL:
        geodetic, tidal = source, target
    elif target in _GEODETIC and source in _TIDAL:
        geodetic, tidal = target, source
    else:
        return None
    datums = tie.get("datums") or {}
    try:
        navd88, tidal_height = float(datums["NAVD88"]), float(datums[tidal])
    except (KeyError, TypeError, ValueError):
        return None
    seam, grids = _seam_to_navd88(geodetic, lon, lat)
    metres = seam + (navd88 - tidal_height) if source == geodetic else (tidal_height - navd88) - seam
    station = f"NOAA CO-OPS station {tie.get('station_id')} ({tie.get('station_name')}, {tie.get('distance_km')} km)"
    return Offset(metres=round(metres, 4), from_frame=source, to_frame=target,
                  source=f"PROJ grids ({', '.join(grids)}) + {station}" if grids else station, at=(lon, lat))


def _refused_by_vdatum(message: Any, source: str, target: str, lon: float, lat: float, candidates: Any) -> DatumError:
    from trid3nt.sources._router.hooks.station_tie import search_note

    note = search_note({"tie_candidates": candidates} if candidates is not None else {}, _tidal_of(source, target))
    return _refuse(
        "DATUM_OFFSET_REFUSED",
        f"NOAA VDatum refused {source} -> {target} in region {_region(lon, lat)!r}, the grid that stands over ({lon}, {lat}): "
        f"{message!r}. {_served_note(lon, lat)}{'; ' + note if note else ''}.")


def datum_offset(point: Any, from_frame: str, to_frame: str) -> Offset:
    """How far ``from_frame``'s zero sits above ``to_frame``'s at a lon/lat point, and who measured it; refuses by name where none is published.

    A frame asked on both sides is one zero. The offset is added to an elevation on ``from_frame`` to read it on ``to_frame``."""
    source, target = _frame(from_frame, "from_frame"), _frame(to_frame, "to_frame")
    lon, lat = (float(v) for v in point)
    here = (lon, lat)
    if source == target:
        return Offset(metres=0.0, from_frame=source, to_frame=target, at=here,
                      source="the same frame on both sides: one zero, nothing to convert")
    if {source, target} <= _GEODETIC:
        found = _local(source, target, lon, lat)
        if found is not None:
            return Offset(metres=round(found[0], 4), from_frame=source, to_frame=target, at=here,
                          source=f"PROJ grids ({', '.join(found[1])})")
    answer = _answer(_asked(source, target, lon, lat))
    candidates = None
    if "errorCode" in answer or _offset_of(answer) == _NO_COVERAGE:
        tie = _tie(lon, lat, source, target)
        composed = _from_tie(tie.get("tie"), source, target, lon, lat)
        if composed is not None:
            return composed
        candidates = tie.get("tie_candidates")
        if "errorCode" in answer:
            raise _refused_by_vdatum(answer.get("message"), source, target, lon, lat, candidates)
        from trid3nt.sources._router.hooks.station_tie import search_note

        note = search_note({"tie_candidates": candidates} if candidates is not None else {}, _tidal_of(source, target))
        raise _refuse(
            "DATUM_OFFSET_NOT_PUBLISHED",
            f"NOAA VDatum's {_region(lon, lat)} grids do not reach ({lon}, {lat}), so the offset between {source} and {target} "
            f"there is not published; {_served_note(lon, lat)}{'; ' + note if note else ''}.")
    metres = _offset_of(answer)
    if metres is None:
        raise _refuse("DATUM_OFFSET_UPSTREAM", f"NOAA VDatum's answer carries no converted height: {answer!r}", retryable=True)
    logger.info("vdatum: %s -> %s at (%.5f, %.5f) = %+.3f m", source, target, lon, lat, metres)
    return Offset(metres=round(metres, 4), from_frame=source, to_frame=target, source="NOAA VDatum",
                  uncertainty_m=_metres(answer.get("uncertainty")), at=here)


def _offset_of(answer: dict[str, Any]) -> float | None:
    try:
        return float(answer["t_z"])
    except (KeyError, TypeError, ValueError):
        return None


def _metres(stated: Any) -> float | None:
    """VDatum's own uncertainty as metres, or ``None`` where it reports none: an EGM2008 conversion answers the string ``NaN``."""
    try:
        value = float(str(stated).strip())
    except (TypeError, ValueError):
        return None
    return round(value, 4) if value == value else None
