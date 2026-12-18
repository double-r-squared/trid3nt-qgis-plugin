"""The reads of a solved scenario: the engine's CSV exports as site tables and point features.

The ``avg_gmf`` export holds one row per site: ``custom_site_id, lon, lat`` then ``gmv_<IMT>`` (the geometric mean
of the run's ground-motion fields) and ``gsd_<IMT>`` (their geometric standard deviation) for each intensity
measure of the job. Line 1 is the engine's own ``#`` metadata line.
"""

from __future__ import annotations

import csv
import io
from typing import Any, Mapping, Sequence

from ..errors import OpenquakeError

__all__ = ["IMT_UNITS", "intensity_measures", "points", "unit_of"]

#: The unit each intensity measure is exported in, from the engine's own ``openquake.hazardlib.imt`` documentation; a
#: measure it does not state a unit for carries none.
IMT_UNITS: Mapping[str, str] = {"PGA": "g", "SA": "g", "PGV": "cm/s", "PGD": "cm", "IA": "m/s", "CAV": "g-s"}

_VALUE, _SPREAD = "gmv_", "gsd_"


def unit_of(imt: str) -> str:
    """The unit an intensity measure is exported in, by its family: ``SA(0.3)`` is ``SA``."""
    return IMT_UNITS.get(imt.partition("(")[0], "")


def _table(text: str) -> tuple[list[str], list[dict[str, str]]]:
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    return list(reader.fieldnames or ()), list(reader)


def intensity_measures(text: str) -> list[str]:
    """The intensity measures an ``avg_gmf`` export holds, in the export's order."""
    header, _ = _table(text)
    return [name[len(_VALUE):] for name in header if name.startswith(_VALUE)]


def points(text: str, imt: str) -> dict[str, Any]:
    """The ``avg_gmf`` export -> one GeoJSON point per site for ``imt``, each carrying the mean and the spread in the measure's unit."""
    header, rows = _table(text)
    if f"{_VALUE}{imt}" not in header or not {"lon", "lat"} <= set(header):
        raise OpenquakeError(f"the avg_gmf export holds no {imt} column over lon and lat: it holds {header}.",
                             error_code="OPENQUAKE_EXPORT_UNREAD")
    spread = f"{_SPREAD}{imt}" in header
    features = []
    for row in rows:
        properties = {"site": row.get("custom_site_id") or row.get("site_id"), "value": float(row[f"{_VALUE}{imt}"]),
                      "unit": unit_of(imt), "measure": imt}
        if spread:
            properties["geometric_std"] = float(row[f"{_SPREAD}{imt}"])
        features.append({"type": "Feature", "properties": properties,
                         "geometry": {"type": "Point", "coordinates": [float(row["lon"]), float(row["lat"])]}})
    if not features:
        raise OpenquakeError("the avg_gmf export holds no site.", error_code="OPENQUAKE_EXPORT_EMPTY")
    return {"type": "FeatureCollection", "features": features}


def hazard_maps(text: str) -> list[tuple[str, str, dict[str, Any]]]:
    """Read the mean hazard map into one point collection per measure and probability."""
    header, rows = _table(text)
    if not rows or not {"lon", "lat"} <= set(header):
        raise OpenquakeError("the hazard map has no sites with longitude and latitude.", error_code="OPENQUAKE_EXPORT_UNREAD")
    result = []
    for column in header:
        if column in {"lon", "lat", "depth"}:
            continue
        imt, separator, poe = column.rpartition("-")
        if not separator:
            raise OpenquakeError(f"invalid hazard map column {column!r}.", error_code="OPENQUAKE_EXPORT_UNREAD")
        features = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [float(row["lon"]), float(row["lat"])]},
                     "properties": {"value": float(row[column]), "measure": imt, "poe": float(poe), "unit": unit_of(imt)}} for row in rows]
        result.append((imt, poe, {"type": "FeatureCollection", "features": features}))
    if not result:
        raise OpenquakeError("the hazard map has no measure columns.", error_code="OPENQUAKE_EXPORT_EMPTY")
    return result


def hazard_curve(text: str, imt: str) -> dict[str, Any]:
    """Chart the first exported site's mean exceedance curve, naming that site."""
    from trid3nt.render.charts import build_chart_payload

    header, rows = _table(text)
    columns = [name for name in header if name.startswith("poe-")]
    if not rows or not columns or not {"lon", "lat"} <= set(header):
        raise OpenquakeError("the hazard curve has no site or levels.", error_code="OPENQUAKE_EXPORT_UNREAD")
    row = rows[0]
    values = [{"level": float(column[4:]), "poe": float(row[column])} for column in columns]
    location = f"{row['lon']}, {row['lat']}"
    return build_chart_payload(
        vega_lite_spec={"data": {"values": values}, "mark": "line",
                        "encoding": {"x": {"field": "level", "type": "quantitative", "title": f"{imt} ({unit_of(imt)})"},
                                     "y": {"field": "poe", "type": "quantitative", "title": "Probability of exceedance"}}},
        title=f"{imt} hazard curve", caption=f"Mean hazard curve at longitude, latitude {location}.")
