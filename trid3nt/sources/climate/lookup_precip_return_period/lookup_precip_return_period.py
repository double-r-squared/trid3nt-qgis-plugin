"""NOAA Atlas 14 point precipitation-frequency lookup; a point outside an Atlas 14 project area refuses."""

from __future__ import annotations

import io
import json
import logging
import math
import os
import re
import tempfile
import time
from collections.abc import Callable
from typing import Any

import requests

from trid3nt_contracts.execution import LayerURI
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.entries import register_entry
from trid3nt.sources.cache import read_through
from trid3nt.sources._fetch_common import (
    FetchError,
    UpstreamAPIError,
    BboxInvalidError,
    _DEFAULT_USER_AGENT,
)

__all__ = [
    "lookup_precip_return_period",
    "PrecipForcingUnavailableError",
]

logger = logging.getLogger("trid3nt.sources.climate.lookup_precip_return_period.lookup_precip_return_period")


class PrecipForcingUnavailableError(FetchError):
    """No design-storm precip source covers the requested point: it lies outside every Atlas 14 project area.
    A NOT-retryable failure with its own ``error_code``, so the caller can narrate the alternative rather than a 5xx."""

    error_code = "PRECIP_FORCING_UNAVAILABLE"
    retryable = False

#
# PFDS is a point-query CSV endpoint with no native bbox lookup: header rows
# naming the atlas volume and project area, then a matrix of depths in inches
# indexed by duration and ARI. The cache key is bbox-equivalent -- the (lat, lon)
# pair quantized to the 1/120-degree source grid -- with ARI and duration as
# ordinary params.


_LOOKUP_PRECIP_RETURN_PERIOD_METADATA = AtomicToolMetadata(
    name="lookup_precip_return_period",
    ttl_class="static-30d",
    source_class="precip_return_period",
)

# The ``/cgi-bin/hdsc/new/`` path 301-redirects to this one, so pointing at the
# final URL saves a round trip; redirects are still followed, so a later path
# change degrades to one extra hop rather than a hard break.
_ATLAS14_PFDS_URL = "https://hdsc.nws.noaa.gov/cgi-bin/new/fe_text_mean.csv"

#: Atlas 14 native source grid: 1/120 degree (~ 30 arc-seconds).
_ATLAS14_GRID_DEG = 1.0 / 120.0

#: The ARI (Average Recurrence Interval) columns Atlas 14 reports -- fixed.
_ATLAS14_ARI_YEARS = [1, 2, 5, 10, 25, 50, 100, 200, 500, 1000]

#: The duration rows Atlas 14 reports -- fixed across volumes.
#: Each entry maps the CSV row label (key) to its duration in hours (value).
_ATLAS14_DURATIONS_HR: dict[str, float] = {
    "5-min": 5 / 60,
    "10-min": 10 / 60,
    "15-min": 15 / 60,
    "30-min": 30 / 60,
    "60-min": 1.0,
    "2-hr": 2.0,
    "3-hr": 3.0,
    "6-hr": 6.0,
    "12-hr": 12.0,
    "24-hr": 24.0,
    "2-day": 48.0,
    "3-day": 72.0,
    "4-day": 96.0,
    "7-day": 168.0,
    "10-day": 240.0,
    "20-day": 480.0,
    "30-day": 720.0,
    "45-day": 1080.0,
    "60-day": 1440.0,
}

def _quantize_lonlat_to_atlas14_grid(
    lat: float, lon: float
) -> tuple[float, float]:
    """Quantize a (lat, lon) pair to Atlas 14's 1/120-degree native grid, snapping to
    the nearest intersection so two callers inside one grid cell hit the same cache
    entry."""
    if not math.isfinite(lat) or not math.isfinite(lon):
        raise BboxInvalidError(f"non-finite location ({lat!r}, {lon!r})")
    if not (-90.0 <= lat <= 90.0):
        raise BboxInvalidError(f"latitude out of range [-90,90]: {lat!r}")
    if not (-180.0 <= lon <= 180.0):
        raise BboxInvalidError(f"longitude out of range [-180,180]: {lon!r}")
    lat_q = round(lat / _ATLAS14_GRID_DEG) * _ATLAS14_GRID_DEG
    lon_q = round(lon / _ATLAS14_GRID_DEG) * _ATLAS14_GRID_DEG
    return round(lat_q, 9), round(lon_q, 9)

def _parse_atlas14_csv(body: str) -> dict[str, Any]:
    """Parse the PFDS CSV -- header lines naming the volume and project area, then a
    matrix indexed by duration and ARI -- into a dict carrying the full matrix and a
    top-level ``vintage_volume`` for provenance."""
    vintage_volume = "unknown"
    project_area = "unknown"
    lines = body.splitlines()
    matrix: dict[str, dict[int, float]] = {}
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("NOAA Atlas 14"):
            vintage_volume = line
            continue
        if line.startswith("Project area:"):
            project_area = line.split(":", 1)[1].strip()
            continue
        # Duration rows look like ``5-min:, 0.553,0.620,...``.
        if ":" not in line:
            continue
        label, _, values_str = line.partition(":")
        label = label.strip()
        if label not in _ATLAS14_DURATIONS_HR:
            continue
        values_clean = [v.strip() for v in values_str.split(",") if v.strip()]
        if len(values_clean) != len(_ATLAS14_ARI_YEARS):
            continue
        try:
            depths = [float(v) for v in values_clean]
        except ValueError:
            continue
        matrix[label] = {ari: depth for ari, depth in zip(_ATLAS14_ARI_YEARS, depths)}
    return {
        "vintage_volume": vintage_volume,
        "project_area": project_area,
        "matrix": matrix,
    }

def _pfds_ca_bundle() -> str:
    """The trust store plus DigiCert's public G2 intermediate, which the PFDS server omits from its chain.

    The chain is still verified to DigiCert Global Root G2 in the standard store; the intermediate only completes it."""
    import tempfile
    from pathlib import Path

    import certifi

    here = Path(__file__).with_name("digicert_global_g2_tls_rsa_sha256_2020_ca1.pem")
    bundle = Path(tempfile.gettempdir()) / "trid3nt_pfds_ca_bundle.pem"
    content = Path(certifi.where()).read_text() + "\n" + here.read_text()
    if not bundle.exists() or bundle.read_text() != content:
        bundle.write_text(content)
    return str(bundle)


def _fetch_atlas14_pfds_bytes(lat: float, lon: float) -> bytes:
    """Fetch the PFDS CSV at (lat, lon) and return the VERBATIM response bytes, so a
    downstream re-parse needs no re-fetch. The body arrives as text/html carrying the
    CSV rather than as text/csv."""
    try:
        resp = requests.get(
            _ATLAS14_PFDS_URL,
            params={
                "lat": str(lat),
                "lon": str(lon),
                "data": "depth",
                "units": "english",
                "series": "pds",  # partial-duration series -- Atlas 14 convention
            },
            headers={"User-Agent": _DEFAULT_USER_AGENT},
            timeout=30.0,
            verify=_pfds_ca_bundle(),
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise UpstreamAPIError(
            f"NOAA Atlas 14 PFDS fetch failed for (lat={lat}, lon={lon}): {exc}"
        ) from exc

    body = resp.text
    if "NOAA Atlas 14" not in body:
        # The PFDS answers an out-of-coverage point with an HTML "not within a
        # project area" page carrying no atlas header.
        raise PrecipForcingUnavailableError(
            f"NOAA Atlas 14 has no project area over (lat={lat}, lon={lon}), and no machine-readable "
            f"point source exists for the older NOAA Atlas 2 that covers parts of the western US. "
            f"Supply observed precipitation through the forcing_raster_uri path (noaa.mrms.qpe, "
            f"ERA5 or gridMET to a precip COG), or choose a point inside an Atlas 14 project area."
        )
    return body.encode("utf-8")

def _pick_duration_label(duration_hours: float) -> str:
    """Find the Atlas 14 duration row matching ``duration_hours`` EXACTLY. The atlas
    publishes a fixed set from 5 minutes to 60 days and no interpolations, so an
    unpublished duration is refused rather than interpolated."""
    for label, hrs in _ATLAS14_DURATIONS_HR.items():
        if abs(hrs - duration_hours) < 1e-9:
            return label
    available_hr = sorted(_ATLAS14_DURATIONS_HR.values())
    raise BboxInvalidError(
        f"duration_hours={duration_hours} not in Atlas 14's published rows "
        f"(available hours: {available_hr})."
    )

@register_entry("source",
    _LOOKUP_PRECIP_RETURN_PERIOD_METADATA,
    # Annotations: readOnlyHint=True, openWorldHint=True (NOAA PFDS API),
    # destructiveHint=False, idempotentHint=True (cache shim deduplicates).

)
def lookup_precip_return_period(
    location: tuple[float, float],
    return_period_years: int,
    duration_hours: float,
    # absorb LLM-invented kwargs (centralized at the server via
    # tool_arg_normalizer, but kept as belt-and-suspenders).
    **_extra_ignored: Any,
) -> dict[str, Any]:
    """Look up a design-storm precipitation depth at a point, in inches.

    Access pattern: Tier 3, a direct HTTPS point query to NOAA PFDS. Returns ONE
    (return period, duration) depth from Atlas 14 as a scalar, not a layer.
    Coverage is the Atlas 14 project areas (most of CONUS, Puerto Rico and the US Virgin
    Islands); a point outside them, such as the Pacific Northwest, raises
    PRECIP_FORCING_UNAVAILABLE rather than guessing.

    Use this when: a design storm is the question, or a rainfall-runoff model
    needs an intensity-duration-frequency input.

    Do NOT use this for: OBSERVED precipitation; future-climate design storms;
    a spatial raster (this is a point service).

    Params: ``location`` as ``(lat, lon)`` -- latitude FIRST, the opposite of the
    bbox convention; ``return_period_years`` and ``duration_hours``, which must be
    values Atlas 14 publishes, since it never interpolates.

    Returns ``precip_inches`` with its units, the snapped location and the atlas
    vintage it came from.
    """
    if not isinstance(location, (tuple, list)) or len(location) != 2:
        raise BboxInvalidError(
            f"location must be a (lat, lon) 2-tuple; got {location!r}"
        )
    if return_period_years not in _ATLAS14_ARI_YEARS:
        raise BboxInvalidError(
            f"return_period_years={return_period_years} not in Atlas 14's published "
            f"ARIs {_ATLAS14_ARI_YEARS}."
        )
    duration_label = _pick_duration_label(duration_hours)

    lat, lon = float(location[0]), float(location[1])
    lat_q, lon_q = _quantize_lonlat_to_atlas14_grid(lat, lon)

    params = {
        "lat": lat_q,
        "lon": lon_q,
        "return_period_years": return_period_years,
        "duration_label": duration_label,
        "series": "pds",
        "units": "english",
    }

    result = read_through(
        metadata=_LOOKUP_PRECIP_RETURN_PERIOD_METADATA,
        params=params,
        ext="csv",
        fetch_fn=lambda: _fetch_atlas14_pfds_bytes(lat_q, lon_q),
    )
    parsed = _parse_atlas14_csv(result.data.decode("utf-8"))
    matrix = parsed["matrix"]
    if duration_label not in matrix or return_period_years not in matrix[duration_label]:
        raise UpstreamAPIError(
            f"NOAA Atlas 14 PFDS response did not contain "
            f"duration={duration_label} x ARI={return_period_years} for "
            f"(lat={lat_q}, lon={lon_q}); parsed matrix labels: "
            f"{list(matrix.keys())[:5]}..."
        )
    depth_inches = matrix[duration_label][return_period_years]
    logger.info(
        "lookup_precip_return_period (lat=%s lon=%s ari=%s dur=%s) -> %.3f inches cache_hit=%s",
        lat_q, lon_q, return_period_years, duration_label, depth_inches, result.hit,
    )
    return {
        "precip_inches": depth_inches,
        "units": "inches",
        "location": [lat_q, lon_q],
        "return_period_years": return_period_years,
        "duration_hours": duration_hours,
        "vintage_volume": parsed["vintage_volume"],
        "project_area": parsed["project_area"],
        "source": "noaa-atlas14-pfds",
    }
