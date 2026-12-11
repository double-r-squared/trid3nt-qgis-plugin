"""flood_extent_observation hooks: the two per-source steps.

``pre_resolve`` turns ``date`` (or None, meaning latest) into the ``(year, doy)`` the
tile URLs template on, BEFORE read_through so a latest request cannot forever serve the
first-cached day; ``envelope`` names the layer and states the composite's detection limits."""

from __future__ import annotations

import datetime as _dt
import json
from typing import Any

from trid3nt_contracts.execution import LegendKey
from trid3nt_contracts.source_spec import SourceSpec

from trid3nt.sources._router import hooks as _hooks
from trid3nt.sources._router.errors import router_empty_error, router_input_error, router_upstream_error

__all__ = ["pre_resolve", "envelope"]

#: LANCE NRT MODIS Global Flood Product, 3-day composite, collection 61.
_PRODUCT = "MCDWD_L3_F3_NRT"
_LANCE_API = (
    "https://nrt3.modaps.eosdis.nasa.gov/api/v2/content/details/allData/61/" + _PRODUCT
)

_CAVEATS = [
    "Satellite flood mapping UNDER-detects flooding beneath vegetation canopy "
    "and in dense urban areas -- this SAR-and-optical detection limit applies "
    "to this MODIS/MCDWD product too; validate against ground truth (surveyed "
    "high-water marks) before treating the extent as complete.",
    "MODIS MCDWD is 250 m: narrow channels, small ponds, and sub-pixel "
    "flooding are missed, and cloud cover in the optical compositing window "
    "leaves data gaps (nodata=255).",
    "This is the NEAR-REAL-TIME 3-day product (a rolling recent window, "
    "provisional) -- NOT the QA'd/reprocessed archive; a specific historical "
    "event may be unavailable.",
]




def _list_dir_names(spec: SourceSpec, url: str) -> list[str]:
    """The child directory names (digit-named) under a LANCE content-details URL."""
    from trid3nt.sources._router.transport import TransportError, TransportNotFound, get_bytes, get_client

    ua = spec.auth.user_agent if spec.auth else "trid3nt_default"
    try:
        raw, _ct, _u = get_bytes(get_client(), url, headers={"User-Agent": ua})
    except TransportNotFound:
        return []
    except TransportError as exc:
        raise router_upstream_error(spec.error_code_prefix, f"LANCE listing failed {url}: {exc}")
    if not raw:
        return []
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise router_upstream_error(spec.error_code_prefix, f"LANCE listing is not valid JSON: {exc}")
    return [
        str(e.get("name"))
        for e in obj.get("content", [])
        if e.get("resourceType") == "Directory" and str(e.get("name") or "").isdigit()
    ]


def _latest_available(spec: SourceSpec) -> tuple[int, int]:
    """Newest available ``(year, day_of_year)`` in the NRT archive."""
    years = [int(n) for n in _list_dir_names(spec, _LANCE_API + "/")]
    if not years:
        raise router_empty_error(
            spec.error_code_prefix,
            "the LANCE MCDWD flood archive listing returned no years.",
            spec.empty_error_suffix,
        )
    year = max(years)
    days = [int(n) for n in _list_dir_names(spec, f"{_LANCE_API}/{year}/")]
    if not days:
        raise router_empty_error(
            spec.error_code_prefix,
            f"no days available under the {year} MCDWD flood archive.",
            spec.empty_error_suffix,
        )
    return year, max(days)


@_hooks.register_hook("flood_extent_observation.pre_resolve")
def pre_resolve(spec: SourceSpec, params: dict[str, Any]) -> dict[str, Any]:
    """Resolve ``date`` to ``{year, doy}``, or walk to the latest when it is None. The
    result merges into params BEFORE read_through, so the resolved day enters the cache
    key rather than a request for "latest"."""
    date = params.get("date")
    if date is None or not str(date).strip():
        year, doy = _latest_available(spec)
        return {"year": year, "doy": doy}
    try:
        d = _dt.date.fromisoformat(str(date).strip())
    except ValueError as exc:
        raise router_input_error(
            spec.error_code_prefix,
            f"date={date!r} is not a valid ISO date (YYYY-MM-DD): {exc}",
            spec.input_error_suffix,
        )
    return {"year": d.year, "doy": d.timetuple().tm_yday}




@_hooks.register_hook("flood_extent_observation.envelope")
def envelope(spec: SourceSpec, params: dict[str, Any], layer: Any, data: bytes | None) -> dict[str, Any]:
    """The layer's name, its classed legend, and the notes naming the composite and its detection limits."""
    obs_date = _dt.date(int(params["year"]), 1, 1) + _dt.timedelta(days=int(params["doy"]) - 1)
    return {
        "name": f"Observed flood extent (MODIS {obs_date.isoformat()})",
        "legend": LegendKey(kind="classed"),
        "notes": [
            f"NASA LANCE {_PRODUCT} 3-day composite for {obs_date.isoformat()} (doy {int(params['doy'])}).",
            *_CAVEATS,
        ],
    }
