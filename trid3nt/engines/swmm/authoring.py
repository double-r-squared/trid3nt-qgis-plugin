"""Read native sections, preserve unrelated lines and scale a named gage to a storm total."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from .errors import SwmmError
from .modules import SWMM


def rows(text):
    section = ""
    for line in text.splitlines():
        words = line.partition(";")[0].split()
        if words and words[0].startswith("["):
            section = words[0].strip("[]").upper()
            words = []
        yield section, words, line


def tables(text):
    found = defaultdict(list)
    for section, words, _ in rows(text):
        if words:
            found[section].append(words)
    return found


def identifier(section, word):
    key = f"{section}_{word.upper()}"
    if section == "REPORT":
        # SWMM matches the report tokens as prefixes (NODE reads NODES).
        return next((name for name in SWMM.MODULE_INPUT if key.startswith(name)), key)
    return key


def held(text):
    values = {}
    for section, words, _ in rows(text):
        if section in ("OPTIONS", "REPORT") and len(words) > 1:
            name = identifier(section, words[0])
            if name in SWMM.MODULE_INPUT:
                values[name] = " ".join(words[1:])
    return values


def override(text, keywords):
    if not keywords:
        return text
    lines = []
    for section, words, line in rows(text):
        if not words or identifier(section, words[0]) not in keywords:
            lines.append(line)
    for section in ("OPTIONS", "REPORT"):
        changes = []
        for key, value in keywords.items():
            slot = SWMM.slot(key)
            if slot.rubrique[0] == section:
                if any(c in str(value) for c in "\r\n;"):
                    raise SwmmError("State one SWMM keyword value per line.", error_code="SWMM_KEYWORD_INVALID")
                changes.append(f"{slot.keyword} {value}")
        if changes:
            lines.extend([f"[{section}]", *changes])
    return "\n".join(lines) + "\n"


def seconds(clock):
    if ":" not in clock:
        return float(clock) * 3600
    parts = [int(v) for v in clock.split(":")]
    if len(parts) not in (2, 3) or any(not 0 <= v < 60 for v in parts[1:]):
        raise ValueError
    return sum(x * scale for x, scale in zip(parts, (3600, 60, 1)))


def pattern(found, name):
    try:
        gage, = [r for r in found["RAINGAGES"] if r[0].casefold() == name.casefold()]
        _, kind, clock, _, source, series = gage
        step = seconds(clock)
        records = [r for r in found["TIMESERIES"] if r[0].casefold() == series.casefold()]
        if source.upper() != "TIMESERIES" or step <= 0 or not records or kind.upper() not in ("INTENSITY", "VOLUME", "CUMULATIVE"):
            raise ValueError
        weights = []
        previous = 0.0
        for i, (_, time, amount) in enumerate(records):
            total = float(amount)
            weight = total - previous if kind.upper() == "CUMULATIVE" else total
            if not math.isfinite(weight) or weight < 0 or not math.isclose(seconds(time), i * step):
                raise ValueError
            weights.append(weight)
            previous = total
        if not sum(weights) > 0:
            raise ValueError
        return gage, records, weights, step * len(records) / 3600
    except (ValueError, OverflowError) as exc:
        raise SwmmError("State pattern_gage naming a published, positive, regular inline rainfall series from hour zero. "
                        "Use elapsed times and one value per interval.", error_code="SWMM_PATTERN_INVALID") from exc


def coordinates(found, epsg):
    from pyproj import Transformer
    from pyproj.exceptions import ProjError

    try:
        transform = Transformer.from_crs(epsg, 4326, always_xy=True)
        xy = {node.casefold(): (float(x), float(y)) for node, x, y in found["COORDINATES"]}
        points = {}
        for section in ("JUNCTIONS", "STORAGE", "DIVIDERS", "OUTFALLS"):
            for node, *_ in found[section]:
                lon, lat = transform.transform(*xy[node.casefold()], errcheck=True)
                if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                    raise ValueError
                points[node] = [lon, lat]
        if not points:
            raise ValueError
        return points
    except (KeyError, ValueError, ProjError) as exc:
        raise SwmmError("Supply [COORDINATES] for every node and state their horizontal epsg.",
                        error_code="SWMM_COORDINATES_INVALID") from exc


def storm(value):
    from trid3nt.sources.climate.lookup_precip_return_period.lookup_precip_return_period import lookup_precip_return_period

    text = value["inp"]
    found = tables(text)
    options = held(text)
    gage, records, weights, hours = pattern(found, value["pattern_gage"])
    coordinates(found, value["epsg"])
    if not found["SUBCATCHMENTS"] or any(len(row) < 3 for row in found["SUBCATCHMENTS"]):
        raise SwmmError("Supply subcatchments draining to the network.", error_code="SWMM_CATCHMENTS_MISSING")
    for key in ("OPTIONS_IGNORE_RAINFALL", "OPTIONS_IGNORE_ROUTING", "REPORT_DISABLED", "REPORT_FLOWSTATS"):
        if options.get(key, SWMM.slot(key).engine_default).upper() == ("NO" if key == "REPORT_FLOWSTATS" else "YES"):
            raise SwmmError(f"Change {key} to enable rainfall, routing and the flood summary.", error_code="SWMM_STORM_DISABLED")
    try:
        def instant(which):
            date = datetime.strptime(options[f"OPTIONS_{which}_DATE"], "%m/%d/%Y")
            return date + timedelta(seconds=seconds(options.get(f"OPTIONS_{which}_TIME", "00:00:00")))

        if instant("END") - instant("START") < timedelta(hours=hours):
            raise ValueError
    except (KeyError, ValueError, OverflowError) as exc:
        raise SwmmError("State START_DATE and END_DATE (MM/DD/YYYY) with a window covering the storm.",
                        error_code="SWMM_WINDOW_INVALID") from exc
    if value["source"] != "lookup_precip_return_period":
        raise SwmmError("Use lookup_precip_return_period or state depth_inches.", error_code="SWMM_SOURCE_UNKNOWN")
    depth = value["depth_inches"]
    facts = {"duration_hours": hours, "pattern_gage": gage[0]}
    if depth is None:
        record = lookup_precip_return_period(location=(value["latitude"], value["longitude"]),
                                            return_period_years=value["return_period_years"], duration_hours=hours)
        facts.update(record)
        depth = record["precip_inches"]
    if not math.isfinite(depth) or depth <= 0:
        raise SwmmError("State a positive finite depth_inches.", error_code="SWMM_DEPTH_INVALID")
    facts["depth_inches"] = depth
    units = options.get("OPTIONS_FLOW_UNITS", SWMM.slot("OPTIONS_FLOW_UNITS").engine_default).upper()
    scale = depth * (25.4 if units in ("CMS", "LPS", "MLD") else 1) / sum(weights)
    # A new series leaves references to the original (including non-rainfall uses) intact.
    names = {row[0].upper() for row in found["TIMESERIES"]}
    index = 1
    while f"DESIGN{index}" in names:
        index += 1
    series = f"DESIGN{index}"
    lines = []
    for section, words, line in rows(text):
        if words and section == "RAINGAGES" and words[0].casefold() == gage[0].casefold():
            line = " ".join([gage[0], "VOLUME", gage[2], gage[3], "TIMESERIES", series])
        elif words and section == "SUBCATCHMENTS":
            words[1] = gage[0]
            line = " ".join(words)
        lines.append(line)
    lines.append("[TIMESERIES]")
    lines.extend(f"{series} {row[1]} {weight * scale:.15g}" for row, weight in zip(records, weights, strict=True))
    return {"text": "\n".join(lines) + "\n", "facts": facts}


def check_staged_run(rundir: Path, *, steering, **_):
    found = tables((rundir / steering).read_text())
    if not found["OUTFALLS"]:
        raise SwmmError("Supply an [OUTFALLS] row.", error_code="SWMM_OUTFALL_MISSING")
    nodes = set()
    for section in ("JUNCTIONS", "STORAGE", "DIVIDERS", "OUTFALLS"):
        for row in found[section]:
            if row[0].upper() in nodes:
                raise SwmmError("Give each node a unique ID.", error_code="SWMM_DUPLICATE_NODE")
            nodes.add(row[0].upper())
    for section in ("CONDUITS", "PUMPS", "ORIFICES", "WEIRS", "OUTLETS"):
        for row in found[section]:
            if len(row) < 3 or any(end.upper() not in nodes for end in row[1:3]):
                raise SwmmError("Connect each link to two declared nodes.", error_code="SWMM_ENDPOINT_MISSING")
    if (found["FILES"] or any(len(r) > 4 and r[4].upper() == "FILE" for r in found["RAINGAGES"])
            or any(len(r) > 1 and r[1].upper() == "FILE" for r in found["TIMESERIES"] + found["TEMPERATURE"])):
        raise SwmmError("Supply a self-contained .inp with inline time series.", error_code="SWMM_EXTERNAL_FILE")
