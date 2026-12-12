"""Delineate a D8 catchment from the cell containing a stated point.

The point is never moved. A cell below the watershed stream threshold refuses
with the nearest viable cell as a fix-it hint; a cut basin also refuses.
"""

from __future__ import annotations

import math
import tempfile
from collections.abc import Mapping
from typing import Annotated, Any

import numpy as np
from pyproj import CRS, Geod, Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform as transform_geometry

from trid3nt_contracts.execution import LayerURI, layer_seed
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.inputs.boundary import RATING
from trid3nt.inputs.geometry import source_uri
from trid3nt.inputs.point import lonlat_of
from trid3nt.routines import OpsError
from trid3nt.routines._hydrology_common import (
    _ENGINE_NOTE,
    _condition_dem,
    _dem_bbox_4326,
    _stage_dem,
    _write_geojson,
    snap_and_delineate_index_space,
)
from trid3nt.routines.condition_dem import _layer as _resolve_layer
from trid3nt.entries import register_entry
from trid3nt.assist.ports import Hydrography, Point, Polygon, Raster, Terrain, Vector

__all__ = ["WatershedPointNotViableError", "delineated_watershed", "delineate_watershed"]

_SNAP_THRESHOLD_CELLS = 100
_OUTLET_HALF_CELLS = 1.5


class WatershedPointNotViableError(OpsError):
    """A stated point whose containing DEM cell is below the stream threshold."""

    retryable = True

    def __init__(self, hint: tuple[float, float, float]) -> None:
        lon, lat, distance_m = hint
        self.hint = {"lon": round(lon, 6), "lat": round(lat, 6), "distance_m": round(distance_m, 1)}
        super().__init__(
            "DELINEATE_WATERSHED_POINT_NOT_VIABLE",
            f"The cell containing the stated point is below the {_SNAP_THRESHOLD_CELLS}-cell stream threshold. "
            f"No point was moved. Nearest viable cell: ({lon:.6f}, {lat:.6f}), {distance_m:.1f} m away. "
            f"Set at to ({lon:.6f}, {lat:.6f}) to delineate from that cell.",
            retryable=True,
        )
        self.suggestions = [
            f"Set at to ({lon:.6f}, {lat:.6f}) ({distance_m:.1f} m away), the nearest viable cell."
        ]


def _point(at: Any) -> tuple[float, float]:
    point = lonlat_of(at)
    if point is None:
        raise OpsError("DELINEATE_WATERSHED_ARGUMENT", "delineate_watershed requires at as a stated point.")
    lon, lat = (float(value) for value in point)
    if not math.isfinite(lon) or not math.isfinite(lat) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise OpsError("DELINEATE_WATERSHED_ARGUMENT", "at must be a finite (longitude, latitude) point in EPSG:4326.")
    return lon, lat


def _cell_area_km2(grid: Any) -> float:
    affine = grid.affine
    res_x, res_y = abs(affine.a), abs(affine.e)
    if not getattr(grid.crs, "is_geographic", False):
        return (res_x * res_y) / 1_000_000.0
    x0, y0 = affine * (0, 0)
    x1, y1 = affine * (grid.shape[1], grid.shape[0])
    lat_c, lon_c = 0.5 * (y0 + y1), 0.5 * (x0 + x1)
    geod = Geod(ellps="WGS84")
    dx_m = geod.inv(lon_c, lat_c, lon_c + res_x, lat_c)[2]
    dy_m = geod.inv(lon_c, lat_c - 0.5 * res_y, lon_c, lat_c + 0.5 * res_y)[2]
    return (dx_m * dy_m) / 1_000_000.0


def _nearest_viable(acc: Any, affine: Any, grid_crs: Any, lon: float, lat: float,
                    grid_x: float, grid_y: float) -> tuple[float, float, float] | None:
    rows, cols = np.nonzero(np.asarray(acc) >= _SNAP_THRESHOLD_CELLS)
    if not len(rows):
        return None
    col_f, row_f = ~affine * (grid_x, grid_y)
    distances = (rows + 0.5 - row_f) ** 2 + (cols + 0.5 - col_f) ** 2
    index = int(np.argmin(distances))
    x, y = affine * (int(cols[index]) + 0.5, int(rows[index]) + 0.5)
    if CRS.from_user_input(grid_crs).to_epsg() not in (None, 4326):
        x, y = Transformer.from_crs(grid_crs, "EPSG:4326", always_xy=True).transform(x, y)
    distance = Geod(ellps="WGS84").inv(lon, lat, float(x), float(y))[2]
    return float(x), float(y), float(distance)


def _outlet_run(geometry: Any, outlet: tuple[float, float], resolution_m: float) -> dict[str, Any]:
    """The basin boundary segment centered on the outlet, one cell on either side."""
    from shapely.geometry import Point
    from shapely.ops import substring

    from trid3nt.inputs.geometry import utm_epsg_for

    basin = shape(geometry) if isinstance(geometry, Mapping) else geometry
    # A traced basin can be several parts; the outlet stands on the one it drains through.
    part = min(basin.geoms, key=lambda g: g.distance(Point(*outlet))) if hasattr(basin, "geoms") else basin
    ring = part.exterior
    epsg = utm_epsg_for(*outlet)
    forward = Transformer.from_crs(4326, epsg, always_xy=True)
    back = Transformer.from_crs(epsg, 4326, always_xy=True)
    metric = transform_geometry(forward.transform, ring)
    at_distance = metric.project(transform_geometry(forward.transform, Point(*outlet)))
    half = _OUTLET_HALF_CELLS * float(resolution_m)
    cut = substring(metric, max(0.0, at_distance - half),
                    min(metric.length, at_distance + half))
    start, end = transform_geometry(back.transform, cut).boundary.geoms
    return {"type": "LineString", "coordinates": [
        [float(start.x), float(start.y)], [float(end.x), float(end.y)]]}


def delineated_watershed(dem: Any, at: Any, *, output_dir: str | None = None) -> LayerURI:
    """Trace and publish the basin and its rating outlet run without moving ``at``."""
    from trid3nt.routines._hydrology_common import (
        HydrologyInputError,
        HydrologyPrimitivesError,
        _flow_analysis,
        _open_dem,
    )

    held = _resolve_layer(dem)
    uri = str(source_uri(held) or "").strip()
    if not uri:
        raise OpsError("DELINEATE_WATERSHED_ARGUMENT", "delineate_watershed takes a DEM layer or raster uri.")
    lon, lat = _point(at)
    try:
        with tempfile.TemporaryDirectory(prefix="delineate-watershed-") as scratch:
            dem_path = _stage_dem(uri, scratch, [])
            grid, dem_values = _open_dem(dem_path)
            fdir, acc = _flow_analysis(grid, dem_values)
            bbox = _dem_bbox_4326(dem_path)
            if not (bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]):
                raise OpsError("DELINEATE_WATERSHED_POINT_OUTSIDE_DEM", "at falls outside the supplied DEM.")

            epsg = CRS.from_user_input(getattr(grid.crs, "crs", grid.crs)).to_epsg()
            if epsg not in (None, 4326):
                into = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True).transform
                out_of = Transformer.from_crs(grid.crs, "EPSG:4326", always_xy=True).transform
                grid_x, grid_y = into(lon, lat)
            else:
                out_of = lambda x, y: (x, y)
                grid_x, grid_y = lon, lat
            col_f, row_f = ~grid.affine * (grid_x, grid_y)
            row, col = math.floor(row_f), math.floor(col_f)
            if not (0 <= row < acc.shape[0] and 0 <= col < acc.shape[1]):
                raise OpsError("DELINEATE_WATERSHED_POINT_OUTSIDE_DEM", "at falls outside the supplied DEM grid.")
            if int(acc[row, col]) < _SNAP_THRESHOLD_CELLS:
                hint = _nearest_viable(acc, grid.affine, grid.crs, lon, lat, grid_x, grid_y)
                if hint is None:
                    raise OpsError(
                        "DELINEATE_WATERSHED_NO_VIABLE_CELL",
                        f"No DEM cell reaches the {_SNAP_THRESHOLD_CELLS}-cell stream threshold. "
                        "Supply a DEM window containing a viable stream cell.",
                    )
                raise WatershedPointNotViableError(hint)

            x_cell, y_cell = grid.affine * (col + 0.5, row + 0.5)
            mask, polygon, (outlet_x, outlet_y), cells = snap_and_delineate_index_space(
                grid, fdir, acc, x_cell, y_cell, snap_search_cells=0)
            if not cells or polygon is None:
                raise OpsError("DELINEATE_WATERSHED_EMPTY", "the cell containing at produced an empty catchment.")
            polygon_lonlat = transform_geometry(out_of, polygon) if epsg not in (None, 4326) else polygon
            outlet_lonlat = out_of(outlet_x, outlet_y)
            truncated = bool(mask[0, :].any() or mask[-1, :].any() or mask[:, 0].any() or mask[:, -1].any())
            if truncated:
                raise OpsError(
                    "DELINEATE_WATERSHED_TRUNCATED",
                    "the basin above at reaches the DEM edge, so its area is a lower bound and its outline is cut. "
                    "Supply a DEM covering the whole catchment and ask again.",
                )

            area_km2 = cells * _cell_area_km2(grid)
            resolution_m = math.sqrt(_cell_area_km2(grid) * 1_000_000.0)
            dem_source = (held.get("source") if isinstance(held, Mapping)
                          else getattr(held, "source", None))
            notes = f"{_ENGINE_NOTE} D8 trace starts at the cell containing at; the point was not moved."
            common = {
                "area_km2": round(area_km2, 4),
                "cell_count": cells,
                "pour_point_lon": lon,
                "pour_point_lat": lat,
                "snapped_lon": float(outlet_lonlat[0]),
                "snapped_lat": float(outlet_lonlat[1]),
                "dem_uri": uri,
                "dem_source": dem_source,
                "dem_resolution_m": round(resolution_m, 2),
                "notes": notes,
            }
            basin = mapping(polygon_lonlat)
            outlet = _outlet_run(basin, (float(outlet_lonlat[0]), float(outlet_lonlat[1])), resolution_m)
            features = [
                {"type": "Feature", "geometry": basin, "properties": {"part": "basin", "type": None, **common}},
                {"type": "Feature", "geometry": outlet, "properties": {"part": "outlet", "type": RATING, **common}},
            ]
            seed = layer_seed()
            out_uri = _write_geojson({"type": "FeatureCollection", "features": features},
                                     "delineated_watershed", seed, output_dir)
            west, south, east, north = (float(value) for value in polygon_lonlat.bounds)
    except OpsError:
        raise
    except HydrologyInputError as exc:
        raise OpsError("DELINEATE_WATERSHED_INPUT", str(exc)) from exc
    except HydrologyPrimitivesError as exc:
        raise OpsError("DELINEATE_WATERSHED_FAILED", f"the watershed could not be delineated ({exc}).") from exc
    except Exception as exc:  # noqa: BLE001 - the refusal names this derive
        raise OpsError("DELINEATE_WATERSHED_FAILED", f"the watershed could not be delineated ({exc}).") from exc
    return LayerURI.published(
        "delineated-watershed", seed=seed, name=f"Watershed at ({lon:.5f}, {lat:.5f})",
        layer_type="vector", uri=out_uri, role="primary",
        bbox=(west, south, east, north),
        notes=["Feature parts basin and outlet carry the basin and the rating outlet run."],
    )


_METADATA = AtomicToolMetadata(name="delineate_watershed", ttl_class="live-no-cache", source_class=None)


@register_entry("routine", _METADATA)
def delineate_watershed(dem: Annotated[Any, Raster, Terrain] = None, at: Annotated[Any, Vector, Point] = None,
                        **_extra_ignored: Any) -> Annotated[LayerURI, Vector, Polygon, Hydrography]:
    """DELINEATE a D8 watershed from the cell containing a stated point on a conditioned DEM.

    ROUTING: "delineate the watershed at this outlet", "trace the basin upstream from this point", "find the catchment for this stream location". The point is never moved; no DEM is fetched.

    `dem` is a DEM raster layer id or uri. `at` is a point in EPSG:4326 unless it names a CRS. Its containing cell must have at least 100 upslope cells, the stream criterion.

    Returns a FeatureCollection layer with basin and rating-outlet features and the pour point, snapped cell, area and DEM fields. A nonviable point refuses with the nearest viable cell and distance; a basin reaching the DEM edge refuses as truncated.
    """
    if dem is None or at is None:
        raise OpsError("DELINEATE_WATERSHED_ARGUMENT", "delineate_watershed requires dem and at.")
    return delineated_watershed(dem, at)
