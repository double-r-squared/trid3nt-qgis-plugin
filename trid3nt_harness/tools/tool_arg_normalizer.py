"""Kwargs cleanup at the dispatch seam, before ``entry.fn(**params)``: aliases and
camelCase keys renamed onto names the signature accepts, a string-form design storm
parsed into its canonical fields, and anything the signature cannot absorb DROPPED
rather than raised. Pure and idempotent - a fresh dict out, the caller's params
untouched, never raises. Every rewrite and drop emits one log line."""

from __future__ import annotations

import difflib
import inspect
import logging
import os
import re
import typing
from collections.abc import Callable
from typing import Any

from trid3nt.inputs.extent import as_bbox

logger = logging.getLogger("trid3nt_harness.tools.tool_arg_normalizer")

__all__ = [
    "autofill_missing_bbox",
    "fuzzy_correct_enum_args",
    "normalize_args",
    "parse_forcing_string",
    "snake_case",
]


#: Bidirectional alias pairs, matched on exact name equality: a tool accepting one side, sent the other, renames.
_BIDIRECTIONAL_ALIASES: tuple[tuple[str, str], ...] = (
    ("return_period_years", "return_period_yr"),
    ("duration_hours", "duration_hr"),
    ("simulation_duration_hours", "simulation_duration_hr"),
    ("year_range", "years_range"),
    ("days_back", "days"),
    ("species_name", "scientific_name"),
)


def _build_alias_map() -> dict[str, str]:
    """Flatten the bidirectional pairs into a directed alias -> canonical map."""
    m: dict[str, str] = {}
    for canon, alias in _BIDIRECTIONAL_ALIASES:
        m[alias] = canon
        m[canon] = alias
    return m


#: Per-tool aliases ``{tool_name: {wrong: right}}``; they win over the generic map.
_TOOL_SPECIFIC_ALIASES: dict[str, dict[str, str]] = {
    "sfincs_flood": {
        # The model reaches for "place" / "location_name" instead of
        # "location_query" because the docstring names places freely.
        "place": "location_query",
        "location_name": "location_query",
        "location": "location_query",
    },
    # The LLM names the state freely; all land on "area" so the server-side ?area= filter engages instead of the CONUS sweep.
    "noaa.nws.alerts.active_nationwide": {
        "state": "area",
        "state_code": "area",
        "state_name": "area",
        "location": "area",
        "region": "area",
    },
    "noaa.nws.alerts.active_scoped": {
        "state": "area",
        "state_code": "area",
        "state_name": "area",
        "location": "area",
        "region": "area",
        "fips": "area",
        "county_fips": "area",
    },
    "fema.nfhl.flood_hazard_zones": {
        # bbox aliases (common across all spatial tools)
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "sfha": "sfha_only",
        "special_flood_hazard": "sfha_only",
        "sfha_filter": "sfha_only",
        "flood_hazard_only": "sfha_only",
        "zones": "zone_filter",
        "flood_zones": "zone_filter",
        "zone_codes": "zone_filter",
        "flood_zone_filter": "zone_filter",
        "zone_types": "zone_filter",
    },
    "noaa.hrrr": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "vars": "variable",
        "fields": "variable",
        "variables": "variable",
        "field": "variable",
        "fcst_hr": "forecast_hour",
        "fhr": "forecast_hour",
        "hour": "forecast_hour",
        "lead_hour": "forecast_hour",
        "lead_time": "forecast_hour",
        "forecast_lead": "forecast_hour",
        "cycle_iso": "cycle",
        "run_time": "cycle",
        "init_time": "cycle",
        "cycle_time": "cycle",
        "model_run": "cycle",
    },
    "noaa.nwm.channel_rt": {
        "comids": "feature_ids",
        "reach_ids": "feature_ids",
        "configuration": "product",
        "model_run": "product",
        "cfg": "product",
        "run_type": "product",
        "model_config": "product",
        "datetime": "valid_time",
        "date": "valid_time",
        "time": "valid_time",
        "timestamp": "valid_time",
        "valid_datetime": "valid_time",
        "fcst_hr": "forecast_hour",
        "fhr": "forecast_hour",
        "hour": "forecast_hour",
        "lead_hour": "forecast_hour",
    },
    "usace.nld.leveed_areas": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "layer_type": "layer",
        "geometry_type": "layer",
        "levee_type": "layer",
        "feature_type": "layer",
        "dataset": "layer",
    },
    "usace.nid": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "region": "bbox",
        "area": "bbox",
        "hazard": "hazard_potential",
        "hazard_class": "hazard_potential",
        "hazard_classification": "hazard_potential",
        "min_height": "min_height_ft",
        "minimum_height": "min_height_ft",
        "min_dam_height": "min_height_ft",
        "min_height_feet": "min_height_ft",
        "height_min": "min_height_ft",
    },
    "usace.nsi": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "region": "bbox",
        "area": "bbox",
    },
    "iem.asos": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "start_date": "start_time",
        "begin": "start_time",
        "start": "start_time",
        "from_time": "start_time",
        "datetime_start": "start_time",
        "time_start": "start_time",
        "end_date": "end_time",
        "end": "end_time",
        "stop": "end_time",
        "to_time": "end_time",
        "datetime_end": "end_time",
        "time_end": "end_time",
    },
    "northwest_knowledge_network.gridmet": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "vars": "variable",
        "field": "variable",
        "variables": "variable",
        "param": "variable",
        "metric": "variable",
        "start": "start_date",
        "begin": "start_date",
        "from_date": "start_date",
        "datetime_start": "start_date",
        "start_time": "start_date",
        "date_start": "start_date",
        "end": "end_date",
        "stop": "end_date",
        "to_date": "end_date",
        "datetime_end": "end_date",
        "end_time": "end_date",
        "date_end": "end_date",
    },
    "noaa.coops.tides": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "start": "start_date",
        "begin": "start_date",
        "from_date": "start_date",
        "start_time": "start_date",
        "datetime_start": "start_date",
        "date_start": "start_date",
        "end": "end_date",
        "stop": "end_date",
        "to_date": "end_date",
        "end_time": "end_date",
        "datetime_end": "end_date",
        "date_end": "end_date",
        "data_type": "product",
        "observation_type": "product",
        "tide_product": "product",
        "measurement": "product",
    },
    "noaa.dc_slr.scenarios": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "scenario": "scenario_ft",
        "scenarios": "scenario_ft",
        "sea_level_rise": "scenario_ft",
        "slr": "scenario_ft",
        "slr_ft": "scenario_ft",
        "rise_ft": "scenario_ft",
        "feet": "scenario_ft",
    },
    "copernicus.sis_water_level_change_timeseries_cmip6": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "start": "start_date",
        "begin": "start_date",
        "from_date": "start_date",
        "start_time": "start_date",
        "datetime_start": "start_date",
        "end": "end_date",
        "stop": "end_date",
        "to_date": "end_date",
        "end_time": "end_date",
        "datetime_end": "end_date",
        "variable": "output",
        "product": "output",
        "data_type": "output",
        "output_type": "output",
        "field": "output",
    },
    "iem.raws": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "start_date": "start_time",
        "begin": "start_time",
        "start": "start_time",
        "from_time": "start_time",
        "datetime_start": "start_time",
        "time_start": "start_time",
        "end_date": "end_time",
        "end": "end_time",
        "stop": "end_time",
        "to_time": "end_time",
        "datetime_end": "end_time",
        "time_end": "end_time",
    },
    "usgs.nldi.navigation": {
        "point": "seed_point",
        "location": "seed_point",
        "coordinate": "seed_point",
        "coordinates": "seed_point",
        "lat_lon": "seed_point",
        "latlon": "seed_point",
        "reach_id": "comid",
        "nhd_id": "comid",
        "feature_id": "comid",
        "nhdplus_id": "comid",
        "nhd_comid": "comid",
        "nav_direction": "direction",
        "navigation": "direction",
        "navigate": "direction",
        "upstream_downstream": "direction",
        "distance": "distance_km",
        "km": "distance_km",
        "length_km": "distance_km",
        "search_distance": "distance_km",
        "max_distance_km": "distance_km",
    },
    "usgs.statsgo": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "attribute": "field",
        "variable": "field",
        "soil_property": "field",
        "property": "field",
        "soil_attribute": "field",
        "soil_field": "field",
        "timeout": "timeout_s",
        "timeout_seconds": "timeout_s",
        "http_timeout": "timeout_s",
        "request_timeout": "timeout_s",
    },
    "noaa.hrrr_smoke": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "vars": "variable",
        "field": "variable",
        "variables": "variable",
        "smoke_variable": "variable",
        "fcst_hr": "forecast_hour",
        "fhr": "forecast_hour",
        "hour": "forecast_hour",
        "lead_hour": "forecast_hour",
        "lead_time": "forecast_hour",
        "cycle_iso": "cycle",
        "run_time": "cycle",
        "init_time": "cycle",
        "cycle_time": "cycle",
        "model_run": "cycle",
    },
    "usgs.three_dep.resolution_tiers": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "res": "resolution",
        "cell_size": "resolution",
        "pixel_size": "resolution",
        "spatial_resolution": "resolution",
        "grid_resolution": "resolution",
        "tile_limit": "max_tiles",
        "max_tile_count": "max_tiles",
        "tiles": "max_tiles",
        "num_tiles": "max_tiles",
        "timeout": "timeout_s",
        "timeout_seconds": "timeout_s",
        "http_timeout": "timeout_s",
        "request_timeout": "timeout_s",
    },
    "landfire.lf2022.canopy_fuels": {
        "bounding_box": "bbox",
        "extent": "bbox",
        "bounds": "bbox",
        "variable": "layer",
        "fuel_layer": "layer",
        "product": "layer",
        "dataset": "layer",
        "layer_name": "layer",
        "fuel_type": "layer",
    },
}


#: Kwargs silently dropped (model-convenience fields that never carry signal).
#: Logged at DEBUG level only.
_SILENT_DROP: frozenset[str] = frozenset(
    {
        "run_name",
        "scenario_id",
        "scenario_name",
        "description",
        "comment",
        "user_intent",
        "explanation",
        "reasoning",
        "purpose",
        "note",
    }
)


_CAMEL_RE = re.compile(r"(?<!^)(?=[A-Z])")


def snake_case(name: str) -> str:
    """Convert ``durationHours`` -> ``duration_hours``; a no-op on snake_case."""
    if "_" in name or name.islower():
        # Already snake-ish (or single lowercase word) -- leave alone.
        return name.lower() if name.isupper() else name
    return _CAMEL_RE.sub("_", name).lower()


def parse_forcing_string(s: str) -> dict[str, int]:
    """Parse a free-text design storm into ``{return_period_years,
    duration_hours}``; either key may be absent. An unrecognizable string yields an
    empty dict, never an error, so the caller can fall back to its defaults."""
    if not s:
        return {}
    out: dict[str, int] = {}
    lower = s.lower()
    m_yr = re.search(r"(\d+)\s*[-_]?\s*(?:yr|year)s?", lower)
    if m_yr:
        try:
            out["return_period_years"] = int(m_yr.group(1))
        except ValueError:
            pass
    m_hr = re.search(r"(\d+)\s*[-_]?\s*(?:hr|hour)s?", lower)
    if m_hr:
        try:
            out["duration_hours"] = int(m_hr.group(1))
        except ValueError:
            pass
    return out


def _accepted_params(fn: Callable[..., Any]) -> tuple[set[str], bool]:
    """``(accepted_param_names, accepts_var_keyword)`` for ``fn``. A ``**kwargs``
    declaration sets the flag, and the normalizer then leaves unknown kwargs alone."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        # Builtins / C-extension callables we can't introspect -- be conservative
        # and pass everything through unchanged.
        return set(), True
    accepted: set[str] = set()
    accepts_var_keyword = False
    for name, p in sig.parameters.items():
        if p.kind is inspect.Parameter.VAR_KEYWORD:
            accepts_var_keyword = True
            continue
        if p.kind is inspect.Parameter.VAR_POSITIONAL:
            continue
        accepted.add(name)
    return accepted, accepts_var_keyword


#: Param names treated as "bbox-like" for the auto-fill. Only
#: REQUIRED (no-default) signature params auto-fill -- an optional bbox means
#: the tool has its own semantics for "absent" and the server must not guess.
_BBOX_AUTOFILL_PARAMS: frozenset[str] = frozenset({"bbox", "aoi_bbox"})


def _valid_aoi(candidate: Any) -> list[float] | None:
    """Coerce + sanity-check an AOI candidate to a finite, ordered bbox."""
    if candidate is None:
        return None
    coerced = as_bbox(candidate)
    if coerced is None or not (coerced[0] < coerced[2] and coerced[1] < coerced[3]):
        return None
    return list(coerced)


def autofill_missing_bbox(
    tool_name: str,
    params: dict[str, Any],
    fn: Callable[..., Any],
    *,
    active_aoi: Any = None,
    case_bbox: Any = None,
) -> dict[str, Any]:
    """Fill a REQUIRED bbox-like param the model OMITTED - first valid wins, in the
    order explicit arg > active canvas AOI > Case bbox. An explicit value is NEVER
    overridden and an optional param never fills; never raises."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return params
    out: dict[str, Any] | None = None
    for name, p in sig.parameters.items():
        if name not in _BBOX_AUTOFILL_PARAMS:
            continue
        if p.kind in (
            inspect.Parameter.VAR_KEYWORD,
            inspect.Parameter.VAR_POSITIONAL,
        ):
            continue
        if p.default is not inspect.Parameter.empty:
            continue  # optional -- the tool's own default owns absence
        if params.get(name) is not None:
            continue  # explicit arg wins; never override
        filled: list[float] | None = None
        source: str | None = None
        for candidate, label in (
            (active_aoi, "active-aoi"),
            (case_bbox, "case-bbox"),
        ):
            filled = _valid_aoi(candidate)
            if filled is not None:
                source = label
                break
        if filled is None:
            continue
        if out is None:
            out = dict(params)
        out[name] = filled
        logger.info(
            "aoi-autofill[%s]: %s <- %s %s (model omitted it)",
            tool_name,
            name,
            source,
            filled,
        )
    return out if out is not None else params


# A string failing a ``Literal[...]`` schema is difflib-matched (cutoff 0.8, case/sep-insensitive) against the declared choices and substituted
# with one log line; below the cutoff the tool's own typed error owns it. Kill-switch ``TRID3NT_ENUM_FUZZY=0`` / off / false.

#: difflib similarity cutoff for an enum correction (assignment-fixed).
_ENUM_FUZZY_CUTOFF = 0.8


def _enum_fuzzy_enabled() -> bool:
    raw = (os.environ.get("TRID3NT_ENUM_FUZZY") or "").strip().lower()
    return raw not in ("0", "off", "false", "no")


def _literal_values(annotation: Any) -> tuple[str, ...]:
    """The STRING choices of a ``Literal`` annotation, through one level of union
    nesting. A non-string literal member disqualifies the param entirely."""
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        vals = typing.get_args(annotation)
        if vals and all(isinstance(v, str) for v in vals):
            return tuple(vals)
        return ()
    # Union / Optional: scan members for a single string-Literal.
    import types as _types

    if origin is typing.Union or origin is getattr(_types, "UnionType", None):
        for member in typing.get_args(annotation):
            vals = _literal_values(member)
            if vals:
                return vals
    return ()


def _literal_choices(fn: Callable[..., Any]) -> dict[str, tuple[str, ...]]:
    """``{param_name: (choice, ...)}`` for every string-Literal param of ``fn``; best-effort, ``{}`` on an unresolvable signature."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return {}
    try:
        hints = typing.get_type_hints(fn)
    except Exception:  # noqa: BLE001 -- string annotations may not resolve
        hints = {}
    out: dict[str, tuple[str, ...]] = {}
    for name, p in sig.parameters.items():
        annotation = hints.get(name, p.annotation)
        if annotation is inspect.Parameter.empty:
            continue
        vals = _literal_values(annotation)
        if vals:
            out[name] = vals
    return out


def _enum_norm(value: str) -> str:
    """Case/separator-insensitive comparison form ('Flood-Depth' -> 'flood_depth')."""
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def fuzzy_correct_enum_args(
    tool_name: str,
    params: dict[str, Any],
    fn: Callable[..., Any],
) -> dict[str, Any]:
    """difflib-correct string args that miss their param's ``Literal`` choices. A
    case/separator-insensitive hit maps straight to the canonical choice; BELOW the
    cutoff the value is left alone, so the tool's typed error still owns it."""
    if not params or not _enum_fuzzy_enabled():
        return params
    choices_by_param = _literal_choices(fn)
    if not choices_by_param:
        return params
    out: dict[str, Any] | None = None
    for name, choices in choices_by_param.items():
        value = params.get(name)
        if not isinstance(value, str) or value in choices:
            continue
        norm_map = {_enum_norm(c): c for c in choices}
        norm_val = _enum_norm(value)
        corrected: str | None = norm_map.get(norm_val)
        if corrected is None:
            close = difflib.get_close_matches(
                norm_val, list(norm_map), n=1, cutoff=_ENUM_FUZZY_CUTOFF
            )
            corrected = norm_map[close[0]] if close else None
        if corrected is None or corrected == value:
            continue
        if out is None:
            out = dict(params)
        out[name] = corrected
        logger.info(
            "tool_arg_normalizer[%s]: fuzzy enum correction %s=%r -> %r "
            "(choices=%s)",
            tool_name,
            name,
            value,
            corrected,
            list(choices),
        )
    return out if out is not None else params


def normalize_args(
    tool_name: str,
    raw_args: dict[str, Any],
    fn: Callable[..., Any],
) -> dict[str, Any]:
    """Normalize ``raw_args`` so ``fn(**normalized)`` will not raise on a model's
    kwarg quirks; ``fn`` is INSPECTED, never called. A function declaring
    ``**kwargs`` keeps every unknown kwarg, otherwise unknowns are dropped."""
    if not raw_args:
        return {}
    accepted, accepts_var_keyword = _accepted_params(fn)
    tool_aliases = _TOOL_SPECIFIC_ALIASES.get(tool_name, {})
    out: dict[str, Any] = {}
    dropped_unknown: list[str] = []
    dropped_silent: list[str] = []

    generic_alias_map = _build_alias_map()
    for key, value in raw_args.items():
        target = key

        # camelCase -> snake_case first so alias chains can match.
        if target not in accepted:
            snake = snake_case(target)
            if snake != target and (
                snake in accepted
                or snake in tool_aliases
                or snake in generic_alias_map
            ):
                logger.debug(
                    "tool_arg_normalizer[%s]: camelCase rename %r -> %r",
                    tool_name,
                    target,
                    snake,
                )
                target = snake

        if target not in accepted and target in tool_aliases:
            mapped = tool_aliases[target]
            if mapped in accepted:
                logger.info(
                    "tool_arg_normalizer[%s]: tool-specific alias %r -> %r",
                    tool_name,
                    key,
                    mapped,
                )
                target = mapped

        if target not in accepted:
            cand = generic_alias_map.get(target)
            if cand and cand in accepted and cand not in out and cand not in raw_args:
                logger.info(
                    "tool_arg_normalizer[%s]: generic alias %r -> %r",
                    tool_name,
                    key,
                    cand,
                )
                target = cand

        if target in accepted:
            # Canonical wins over an alias on conflict.
            if target not in out:
                out[target] = value
        elif accepts_var_keyword:
            out[key] = value
        elif key in _SILENT_DROP or target in _SILENT_DROP:
            dropped_silent.append(key)
        else:
            dropped_unknown.append(key)

    # String-form forcing: extract year/hour only where the tool accepts them and the LLM sent no explicit field.
    forcing_str = raw_args.get("forcing") or raw_args.get("rainfall_event")
    if isinstance(forcing_str, str) and (
        "return_period_years" in accepted or "duration_hours" in accepted
    ):
        parsed = parse_forcing_string(forcing_str)
        for parsed_key, parsed_val in parsed.items():
            if parsed_key in accepted and parsed_key not in out:
                logger.info(
                    "tool_arg_normalizer[%s]: parsed forcing string %r -> %s=%s",
                    tool_name,
                    forcing_str,
                    parsed_key,
                    parsed_val,
                )
                out[parsed_key] = parsed_val

    # The LLM emits ``bbox`` as a STRING; coerce when the tool accepts bbox and the value is a recognizable 4-number box, else leave it for the tool's validator.
    if "bbox" in accepted and "bbox" in out and not (
        isinstance(out["bbox"], (list, tuple))
        and len(out["bbox"]) == 4
        and all(isinstance(v, (int, float)) for v in out["bbox"])
    ):
        coerced = as_bbox(out["bbox"])
        if coerced is not None:
            logger.info(
                "tool_arg_normalizer[%s]: coerced bbox %r -> %s",
                tool_name,
                out["bbox"],
                coerced,
            )
            out["bbox"] = list(coerced)

    out = fuzzy_correct_enum_args(tool_name, out, fn)

    if dropped_silent:
        logger.debug(
            "tool_arg_normalizer[%s]: silently dropped %s (convenience kwargs)",
            tool_name,
            dropped_silent,
        )
    if dropped_unknown:
        logger.info(
            "tool_arg_normalizer[%s]: dropped unknown kwargs %s (signature accepts %s)",
            tool_name,
            dropped_unknown,
            sorted(accepted),
        )

    return out
