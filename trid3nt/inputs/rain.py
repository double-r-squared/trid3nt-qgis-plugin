"""RAIN over a place: the depth that fell in each interval, on the run's clock.

A record states its instants and the depth that fell from each; the cadence is the
record's own, never assumed. What file or keyword a storm becomes is the engine's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from trid3nt.settings import setting

from trid3nt_contracts.coverage import UnitField, Member

from .fields import Record
from .observation import ObservationError, _median_gap, convert
from .temporal import Series, TemporalShapeError

__all__ = ["DesignStorm", "Rain", "rain"]

_CODE = "RAIN_INVALID"

#: How a hyetograph no source states a field map for is read: instants under ``times``, depths under
#: ``precip_mm`` in the unit its ``units`` field states.
_STATED: Mapping[str, Member] = {
    "time": Member(field="times"),
    "series": Member(field="precip_mm", unit=UnitField(field="units")),
}


@dataclass(frozen=True, slots=True)
class DesignStorm:
    """A stated constant rate in mm/day and optional duration in hours."""

    mm_per_day: float
    hours: float | None = None


@dataclass(frozen=True, slots=True)
class Rain:
    """Gross rain as depths per interval: each instant OPENS the interval its depth fell over."""

    #: Millimetres per interval, on a clock whose zero is the moment the run opens at.
    series: Series
    #: The length of one interval, in seconds.
    interval_s: float

    @classmethod
    def every(cls, interval_s: float, depths_mm: Sequence[float]) -> "Rain":
        """Depths stated at a cadence with no stamps: the first interval opens at zero."""
        return cls(Series([n * float(interval_s) for n in range(len(depths_mm))],
                          depths_mm, units="mm"), float(interval_s))

    @property
    def peak_mm_per_s(self) -> float:
        return max(self.series.values) / self.interval_s


def rain(source: Any, *, fields: Mapping[str, Member] | None = None, producer: str = "",
         at: Any = None, label: str = "rain", code: str = _CODE) -> Rain | DesignStorm | None:
    """THE ingestion: a fetched rainfall record -> its depths per interval, in millimetres.

    The record states its instants under its ``time`` member and its depths under its ``series``
    member, read by the source's ``fields``; ``at`` is the run's zero."""
    if source is None:
        return None
    if isinstance(source, (Rain, DesignStorm)):
        return source
    import pandas as pd
    from .link_values import file_series

    source = file_series(source)
    if isinstance(source, pd.Series):
        from .link_values import series_record

        source = series_record(source)
    if isinstance(source, Mapping) and "time" in source and "series" in source and not fields:
        source = {**source, "times": source["time"], "precip_mm": source["series"]}
    if isinstance(source, Mapping) and not fields and "mm_per_day" in source:
        return DesignStorm(source["mm_per_day"], source.get("hours"))
    if isinstance(source, Mapping) and not fields and "values" in source:
        if "step_s" not in source:
            raise ObservationError(code, f"{label} needs its series step_s.")
        return Rain.every(source["step_s"], source["values"])
    if isinstance(source, Series):
        series = source.in_units("mm")
        gaps = [b - a for a, b in zip(series.times_s, series.times_s[1:])]
        if any(abs(gap - gaps[0]) > 1e-6 for gap in gaps[1:]):
            raise ObservationError(code, f"{label} needs a series with a regular step.")
        return Rain(series, gaps[0])
    if isinstance(source, (list, tuple)):
        raise ObservationError(code, f"{label} needs its series step; state Rain.every(step_s, depths_mm).")
    rec = Record(source, dict(fields or _STATED), source=producer or label) \
        if isinstance(source, Mapping) else None
    times = rec.stated("time") if rec is not None else None
    depths = rec.stated("series") if rec is not None else None
    if depths is None or times is None:
        raise ObservationError(
            code, f"{label} is no rainfall record: one states its instants and the depth "
            "that fell from each under the fields its source maps as time and series, and "
            "this states " + (f"{', '.join(map(str, source)) or 'nothing'}."
                              if isinstance(source, Mapping)
                              else f"a {type(source).__name__}."))
    units = rec.unit("series")
    try:
        series = Series.from_samples(
            list(zip(times, (convert(depth, units, "mm") for depth in depths),
                     strict=True)), units="mm", at=at)
    except (ValueError, TemporalShapeError) as why:
        raise ObservationError(code, f"{label} states no hyetograph: {why}") from why
    import pandas as pd

    cadence = _median_gap(series.times_s)
    hole = setting("RAIN_HOLE_INTERVALS")
    stamps = sorted(pd.to_datetime(list(times), utc=True))
    for before, after in zip(stamps, stamps[1:]):
        if (after - before).total_seconds() >= hole * cadence:
            raise ObservationError(
                code, f"{label} has a hole: it reports every {cadence:g} s and "
                f"states nothing between {before:%Y-%m-%d %H:%M} and "
                f"{after:%Y-%m-%d %H:%M} UTC. A depth nobody reported is not a "
                "dry interval; narrow the window to one side of the hole or "
                "pick a source that covers it.")
    return Rain(series, cadence)
