"""The D8 delineation operation over a conditioned DEM, with no network.

The DEMs are SYNTHETIC (a south-draining V-valley, a closed catchment on a projected grid) handed straight to the
operation, so the full chain runs for real. The catchment is traced from the cell holding the stated point, which is never
moved; a projected grid still answers in lon/lat; its rating outlet run is a few cells wide; a point off any stream refuses
with the nearest viable cell, and a basin cut by the DEM edge refuses as a lower bound."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_bounds
from shapely.geometry import Point, shape

from trid3nt.routines import OpsError
from trid3nt.routines.condition_dem import conditioned_dem
from trid3nt.routines.delineate_watershed import WatershedPointNotViableError, delineated_watershed

# Synthetic geographic grid: 60x60 cells of 0.001 deg.
N = 60
RES = 0.001
WEST, SOUTH = -117.05, 34.00
EAST, NORTH = WEST + N * RES, SOUTH + N * RES

CENTER_COL = 30


def _lonlat(col: float, row: float) -> tuple[float, float]:
    """(col, row) cell indices -> cell-center lon/lat (row 0 = NORTH edge)."""
    return (WEST + (col + 0.5) * RES, NORTH - (row + 0.5) * RES)


def _valley(rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """South-draining V-valley: 1 m/row down-valley, 2 m/col cross slope."""
    return 500.0 - rows[:, None] * 1.0 + np.abs(cols[None, :] - CENTER_COL) * 2.0


def _write(path: str, z: np.ndarray, transform, crs: str) -> str:
    with rasterio.open(path, "w", driver="GTiff", height=z.shape[0],
                       width=z.shape[1], count=1, dtype="float32", crs=crs,
                       transform=transform, nodata=-9999.0) as dst:
        dst.write(z.astype("float32"), 1)
    return path


@pytest.fixture()
def valley_dem(tmp_path) -> str:
    z = _valley(np.arange(N, dtype=np.float64), np.arange(N, dtype=np.float64))
    return _write(str(tmp_path / "valley.tif"), z,
                  from_bounds(WEST, SOUTH, EAST, NORTH, N, N), "EPSG:4326")


@pytest.fixture()
def valley_dem_5070(tmp_path) -> str:
    """The same valley on a PROJECTED grid (Albers metres) - what 3DEP hands over.

    The row published is EPSG:4326, so the trace has to go into this grid and the
    catchment has to come back out of it."""
    from pyproj import Transformer

    into = Transformer.from_crs(4326, 5070, always_xy=True).transform
    west_m, south_m = into(WEST, SOUTH)
    east_m, north_m = into(EAST, NORTH)
    z = _valley(np.arange(N, dtype=np.float64), np.arange(N, dtype=np.float64))
    return _write(str(tmp_path / "valley_5070.tif"), z,
                  from_bounds(west_m, south_m, east_m, north_m, N, N), "EPSG:5070")


def _bowl_dem(path: str, origin_lon: float, top_lat: float, dx: float,
              n: int) -> tuple:
    """A convergent paraboloid bowl (lowest at the centre) at a given origin.

    Every cell drains inward, so the centre outlet captures the whole convergent
    interior - a large, non-degenerate basin. Returns its pour point."""
    from rasterio.transform import from_origin

    rows, cols = np.mgrid[0:n, 0:n]
    oi = oj = n // 2
    z = ((rows - oi) ** 2 + (cols - oj) ** 2 + 1.0).astype("float32")
    _write(path, z, from_origin(origin_lon, top_lat, dx, dx), "EPSG:4326")
    return (origin_lon + oj * dx, top_lat - oi * dx)


def _features(result) -> dict:
    import json

    with open(result.uri, encoding="utf-8") as handle:
        return {f["properties"]["part"]: f for f in json.load(handle)["features"]}


@pytest.fixture()
def coweeta(tmp_path):
    """A closed 100 x 100 catchment of 30 m cells on Albers metres, its rim a ridge and its outlet a corridor south."""
    from pyproj import Transformer
    from rasterio.transform import from_origin

    at = (-83.40402, 35.05746)
    center_x, center_y = Transformer.from_crs(4326, 5070, always_xy=True).transform(*at)
    n, center = 100, 50
    rows, cols = np.mgrid[0:n, 0:n]
    radius = np.hypot(rows - center, cols - center)
    elevations = 500.0 + (center - rows) * 0.5 + np.abs(cols - center) * 2.0
    elevations[(radius >= 18) & (radius <= 21)] = 700.0
    corridor = (np.abs(cols - center) <= 2) & (rows >= center)
    elevations[corridor] = 480.0 - (rows[corridor] - center) * 0.5
    elevations[radius > 21] = 450.0 - (radius[radius > 21] - 21) * 0.5
    raw = _write(str(tmp_path / "coweeta_dem.tif"), elevations,
                 from_origin(center_x - (center + 0.5) * 30, center_y + (center + 0.5) * 30, 30, 30), "EPSG:5070")
    return conditioned_dem(raw, output_dir=str(tmp_path)), at


def test_the_catchment_is_traced_from_the_cell_holding_the_point_and_the_point_is_not_moved(coweeta, tmp_path):
    from pyproj import Geod

    from trid3nt.inputs.boundary import RATING

    conditioned, at = coweeta
    parts = _features(delineated_watershed(conditioned, at, output_dir=str(tmp_path)))
    basin, outlet = parts["basin"], parts["outlet"]
    snapped = (basin["properties"]["snapped_lon"], basin["properties"]["snapped_lat"])
    assert Geod(ellps="WGS84").inv(*at, *snapped)[2] < 1.0
    assert (basin["properties"]["pour_point_lon"], basin["properties"]["pour_point_lat"]) == at
    assert basin["properties"]["cell_count"] > 0 and basin["properties"]["area_km2"] > 0.0
    assert outlet["properties"]["type"] == RATING and basin["properties"]["type"] is None
    assert shape(basin["geometry"]).buffer(0.001).contains(Point(*at))
    assert shape(outlet["geometry"]).geom_type == "LineString" and len(outlet["geometry"]["coordinates"]) == 2


def test_a_projected_dem_still_answers_in_lon_lat(coweeta, tmp_path):
    conditioned, at = coweeta
    basin = _features(delineated_watershed(conditioned, at, output_dir=str(tmp_path)))["basin"]
    west, south, east, north = shape(basin["geometry"]).bounds
    assert -180 <= west < east <= 180 and -90 <= south < north <= 90
    assert abs(west - at[0]) < 0.1 and abs(south - at[1]) < 0.1


def test_the_basin_does_not_swing_with_the_point_clicked_inside_its_cell(coweeta, tmp_path):
    """The trace starts at the cell, so a point anywhere inside that cell is one catchment."""
    conditioned, at = coweeta
    first = _features(delineated_watershed(conditioned, at, output_dir=str(tmp_path)))["basin"]["properties"]["cell_count"]
    nudged = (at[0] + 0.00005, at[1] + 0.00005)
    second = _features(delineated_watershed(conditioned, nudged, output_dir=str(tmp_path)))["basin"]["properties"]["cell_count"]
    assert abs(first - second) <= 0.01 * first


def test_a_point_off_the_grid_refuses(valley_dem, tmp_path):
    conditioned = conditioned_dem(valley_dem, output_dir=str(tmp_path))
    with pytest.raises(OpsError) as error:
        delineated_watershed(conditioned, (WEST - 1.0, SOUTH), output_dir=str(tmp_path))
    assert error.value.error_code == "DELINEATE_WATERSHED_POINT_OUTSIDE_DEM"


def test_a_missing_dem_refuses_rather_than_fetching_one(tmp_path):
    with pytest.raises(OpsError):
        delineated_watershed(None, (WEST, SOUTH), output_dir=str(tmp_path))


def test_nonviable_cell_refuses_with_nearest_viable_fixit(valley_dem, tmp_path):
    conditioned = conditioned_dem(valley_dem, output_dir=str(tmp_path))
    at = _lonlat(CENTER_COL + 15, 30)
    with pytest.raises(WatershedPointNotViableError) as error:
        delineated_watershed(conditioned, at, output_dir=str(tmp_path))
    assert isinstance(error.value, OpsError)
    assert error.value.error_code == "DELINEATE_WATERSHED_POINT_NOT_VIABLE"
    assert error.value.retryable is True
    assert error.value.hint["distance_m"] > 0
    assert "nearest viable cell" in str(error.value).lower()
    assert "no point was moved" in str(error.value).lower()


def test_delineation_refuses_a_basin_cut_by_the_dem_edge(valley_dem, tmp_path):
    conditioned = conditioned_dem(valley_dem, output_dir=str(tmp_path))
    with pytest.raises(OpsError) as error:
        delineated_watershed(conditioned, _lonlat(CENTER_COL, 59), output_dir=str(tmp_path))
    assert error.value.error_code == "DELINEATE_WATERSHED_TRUNCATED"
    assert "DEM edge" in str(error.value)


def test_the_outlet_stands_on_the_part_of_a_several_part_basin_it_drains_through():
    from shapely.geometry import MultiPolygon, box, mapping

    from trid3nt.routines.delineate_watershed import _outlet_run

    basin = MultiPolygon([box(-83.40, 35.05, -83.39, 35.06), box(-83.30, 35.05, -83.29, 35.06)])
    run = _outlet_run(mapping(basin), (-83.395, 35.05), 30.0)
    xs = [x for x, _ in run["coordinates"]]
    assert len(run["coordinates"]) == 2 and all(-83.40 <= x <= -83.39 for x in xs)
