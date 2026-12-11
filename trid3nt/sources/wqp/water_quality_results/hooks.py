"""Water Quality Portal: monitoring stations, each with its latest numeric result.

Station locations (``wqp.what_sites``) LEFT-joined with the latest numeric Result per
site (``wqp.get_results``, resultPhysChem profile, latest by ActivityStartDate). A feature is the station
record whole, with the latest result's whole row beside it as ``result.<field>``. Zero
stations is the typed empty, never an empty layer."""

from __future__ import annotations

import logging
import math
from typing import Any

from trid3nt_contracts.source_spec import SourceSpec

from trid3nt.sources._router.errors import router_empty_error, router_input_error
from trid3nt.sources._router.hooks import register_hook
from trid3nt.sources._router.hooks.dataretrieval import retrieve

__all__ = ["validate", "features"]

logger = logging.getLogger(__name__)


def _bbox_str(bbox: list[float]) -> str:
    return ",".join(str(v) for v in bbox)


def _str_or_none(v: Any) -> str | None:
    """Trimmed str, or None for pandas NaN / None / empty."""
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    s = str(v).strip()
    return s or None


def _float_or_none(v: Any) -> float | None:
    """A finite float, or None for pandas NaN / None / empty / non-numeric."""
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    try:
        value = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _record(rd: dict[str, Any]) -> dict[str, Any]:
    """One portal row as the service published it: every field under its own name, the frame's hole as null."""
    return {str(k): (None if v is None or (isinstance(v, float) and math.isnan(v)) else (v.item() if hasattr(v, "item") else v))
            for k, v in rd.items()}


def _latest_results_by_site(res_df: Any) -> dict[str, dict[str, Any]]:
    """Latest NUMERIC result per MonitoringLocationIdentifier: a non-numeric
    ResultMeasureValue is skipped, and a row wins only when its ActivityStartDate is
    strictly LATER than the current best, so first-seen wins on an equal date."""
    latest: dict[str, dict[str, Any]] = {}
    cols = set(res_df.columns)
    if "MonitoringLocationIdentifier" not in cols:
        return latest
    # Read as RECORDS, not tuples: a WQP column whose name carries a slash -
    # ``ResultMeasure/MeasureUnitCode``, the unit every reading is in - is not an
    # identifier, and a named tuple renames it to its position.
    for rd in res_df.to_dict(orient="records"):
        site_id = (_str_or_none(rd.get("MonitoringLocationIdentifier")) or "")
        if not site_id:
            continue
        raw_val = _str_or_none(rd.get("ResultMeasureValue"))
        if raw_val is None:
            continue
        try:
            value = float(raw_val)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value):
            continue
        date = _str_or_none(rd.get("ActivityStartDate")) or ""
        cur = latest.get(site_id)
        if cur is not None and date <= cur["date"]:
            continue
        latest[site_id] = {
            "value": value,
            "unit": _str_or_none(rd.get("ResultMeasure/MeasureUnitCode")) or "",
            "date": date,
            "fraction": _str_or_none(rd.get("ResultSampleFractionText")) or "",
            "characteristic": _str_or_none(rd.get("CharacteristicName")) or "",
            "record": _record(rd),
        }
    return latest


def _wqp_date(valid_time: Any) -> dict[str, str]:
    """The instant a run asks about, as the WQP's own upper date bound.

    The portal reads MM-DD-YYYY; anything unparseable states no bound at all,
    which is the whole archive and the same answer this fetch gave before."""
    import datetime as _dt

    if not valid_time:
        return {}
    try:
        read = _dt.datetime.fromisoformat(str(valid_time).replace("Z", "+00:00"))
    except ValueError:
        return {}
    return {"startDateHi": read.strftime("%m-%d-%Y")}


@register_hook("wqp.validate")
def validate(spec: SourceSpec, params: dict[str, Any]) -> None:
    """A bbox and a characteristic, before the cache and the network."""
    if params.get("bbox") is None:
        raise router_input_error(
            spec.error_code_prefix,
            "wqp.water_quality_results requires bbox=(west, south, east, north) in "
            "EPSG:4326 for the area of interest (a watershed/sub-basin).",
            spec.input_error_suffix,
        )
    char = params.get("characteristic")
    if not char or not str(char).strip():
        raise router_input_error(
            spec.error_code_prefix,
            "characteristic is required (e.g. 'nitrate', 'lead', 'arsenic', 'pH', "
            "'dissolved_oxygen', 'specific_conductance')",
            spec.input_error_suffix,
        )


@register_hook("wqp.features")
def features(spec: SourceSpec, params: dict[str, Any], *,
             timeout_s: float) -> list[dict[str, Any]]:
    """The WQP point features: each station left-joined with its latest result."""
    import dataretrieval.wqp as wqp

    prefix = spec.error_code_prefix
    bbox = params.get("bbox")
    characteristic = params.get("characteristic")
    bbstr = _bbox_str(bbox)
    # The run asks what the water carried at ITS OWN moment, so the window CLOSES
    # at that instant and the latest sample on or before it is the reading. No
    # lower bound is stated: a measurement stands until the next one replaces it,
    # and a window nobody measured would be a number this code invented.
    window = _wqp_date(params.get("valid_time"))

    # 1. Station service -- the authoritative monitoring-location locations.
    sites_df, _ = retrieve(spec, wqp.what_sites, bBox=bbstr,
                           characteristicName=characteristic, **window)

    stations: dict[str, dict[str, Any]] = {}
    if sites_df is not None and len(sites_df):
        # By record, never itertuples: a tuple renames the "A/B" columns to positions.
        for rd in sites_df.to_dict(orient="records"):
            site_id = _str_or_none(rd.get("MonitoringLocationIdentifier"))
            if not site_id:
                continue
            try:
                lon = float(rd.get("LongitudeMeasure"))
                lat = float(rd.get("LatitudeMeasure"))
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(lon) and math.isfinite(lat)):
                continue
            # The well's own depth below land surface, the best published depth
            # for the layer pick; the hole depth is the fallback when the well
            # depth is absent. Both are feet in the Station service.
            well_depth = _float_or_none(rd.get("WellDepthMeasure/MeasureValue"))
            well_unit = _str_or_none(rd.get("WellDepthMeasure/MeasureUnitCode"))
            if well_depth is None:
                well_depth = _float_or_none(rd.get("WellHoleDepthMeasure/MeasureValue"))
                well_unit = _str_or_none(rd.get("WellHoleDepthMeasure/MeasureUnitCode"))
            stations[site_id] = {
                "lon": lon,
                "lat": lat,
                "depth": well_depth,
                "depth_unit": well_unit or "",
                "record": _record(rd),
            }

    # 2. Honest typed error if no sites -- never an empty success layer.
    if not stations:
        raise router_empty_error(
            prefix,
            f"No Water Quality Portal monitoring sites found for "
            f"characteristic={characteristic!r} in bbox={bbox!r}. The WQP Station "
            f"service returned zero locations; try a different area, a different "
            f"characteristic, or a wider bbox over a monitored watershed.",
            spec.empty_error_suffix,
        )

    # 3. Result service -- latest numeric sample per site (best-effort decoration).
    res_df, _ = retrieve(spec, wqp.get_results, bBox=bbstr,
                         characteristicName=characteristic,
                         dataProfile="resultPhysChem", **window)
    results = _latest_results_by_site(res_df)

    # 4. Left-join: one record per station; latest result decorates (or nulls).
    feats: list[dict[str, Any]] = []
    for site_id, loc in stations.items():
        res = results.get(site_id) or {}
        feats.append(
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [loc["lon"], loc["lat"]]},
             "properties": loc["record"],
             "produced": {
                 "value": res.get("value"),
                 "depth": loc.get("depth"),
                 "depth_unit": loc.get("depth_unit") or "",
                 **{f"result.{k}": v for k, v in (res.get("record") or {}).items()},
             }}
        )
    logger.info(
        "wqp: %d site(s); %d carry a latest %s value",
        len(feats),
        sum(1 for f in feats if f["produced"]["value"] is not None),
        characteristic,
    )
    return feats
