"""Regular-grid geometry: a geographic bbox + cell counts, or a metre cell edge, -> the canonical
origin / spans / cell-size / row-col mesh counts a regular deck runs on.

A screening geometry, not a projected mesh."""

from __future__ import annotations

import math
from dataclasses import dataclass

from trid3nt.inputs.geometry import COS_LAT_FLOOR, METRES_PER_DEGREE

__all__ = [
    "RegularGrid",
    "regular_grid",
    "regular_grid_from_bbox",
]


@dataclass(frozen=True)
class RegularGrid:
    """Regular-grid geometry derived from a geographic bbox + cell counts."""

    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    #: cell (mesh) counts across the bbox, at least 1
    ncol: int
    nrow: int
    #: cell size in DEGREES (span / count) -- what a spherical deck writes
    dlon: float
    dlat: float
    #: physical spans in metres at the centre latitude
    span_x_m: float
    span_y_m: float
    #: centre-latitude deg->m scales used for the conversion (provenance)
    m_per_deg_lon: float
    m_per_deg_lat: float

    @property
    def centre_lat(self) -> float:
        return 0.5 * (self.min_lat + self.max_lat)

    @property
    def n_cells(self) -> int:
        return self.ncol * self.nrow


def _spans(bbox: tuple[float, float, float, float], who: str) -> tuple[float, float, float, float, float, float, float, float]:
    """The box's corners and its metre spans and scales, refusing one with no area."""
    min_lon, min_lat, max_lon, max_lat = (float(v) for v in bbox)
    if not (max_lon > min_lon and max_lat > min_lat):
        raise ValueError(
            f"{who}: degenerate bbox {bbox!r} "
            "(need max_lon > min_lon and max_lat > min_lat)"
        )
    centre_lat = 0.5 * (min_lat + max_lat)
    # Angular <-> metre conversion is a local equirectangular scale taken at the
    # bbox centre latitude: METRES_PER_DEGREE per degree of latitude, times cos(lat) for longitude.
    m_per_deg_lon = METRES_PER_DEGREE * max(COS_LAT_FLOOR, math.cos(math.radians(centre_lat)))
    return (min_lon, min_lat, max_lon, max_lat,
            (max_lon - min_lon) * m_per_deg_lon, (max_lat - min_lat) * METRES_PER_DEGREE, m_per_deg_lon, METRES_PER_DEGREE)


def regular_grid(bbox: tuple[float, float, float, float], ncol: int, nrow: int) -> RegularGrid:
    """Derive a :class:`RegularGrid` from a lon/lat ``bbox`` + the cell counts along each axis.

    ``bbox`` is EPSG:4326 (min_lon, min_lat, max_lon, max_lat)."""
    min_lon, min_lat, max_lon, max_lat, span_x_m, span_y_m, m_lon, m_lat = _spans(bbox, "regular_grid")
    if ncol < 1 or nrow < 1:
        raise ValueError(f"regular_grid: cell counts must be at least 1, got {ncol!r} x {nrow!r}")
    return RegularGrid(
        min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat,
        ncol=int(ncol), nrow=int(nrow),
        dlon=(max_lon - min_lon) / ncol, dlat=(max_lat - min_lat) / nrow,
        span_x_m=span_x_m, span_y_m=span_y_m,
        m_per_deg_lon=m_lon, m_per_deg_lat=m_lat,
    )


def regular_grid_from_bbox(
    bbox: tuple[float, float, float, float],
    resolution_m: float,
) -> RegularGrid:
    """Derive a :class:`RegularGrid` from a lon/lat ``bbox`` + a metre cell edge, fitted to the box as a whole number of cells.

    ``bbox`` is EPSG:4326 (min_lon, min_lat, max_lon, max_lat)."""
    if not (resolution_m > 0) or not math.isfinite(resolution_m):
        raise ValueError(
            f"regular_grid_from_bbox: resolution_m must be positive/finite, got {resolution_m!r}"
        )
    *_, span_x_m, span_y_m, _, _ = _spans(bbox, "regular_grid_from_bbox")
    return regular_grid(bbox, max(1, int(round(span_x_m / resolution_m))), max(1, int(round(span_y_m / resolution_m))))
