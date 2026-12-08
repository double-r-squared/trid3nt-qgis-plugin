"""Many georeferenced tiles onto ONE AOI grid: the shared raster-row mechanic.

Every tiled elevation row - the nearshore tiles, the regional fine tiles, the
global relief, the national bathymetric surface - reads the same way: pick the
tiles, open each over /vsicurl, window-read the AOI, reproject onto one shared
bbox-clipped grid, last source wins. Only the tile PICK is a row's own."""

# Raw heterogeneous tiles are NEVER merged directly (a mixed-CRS merge raises on orientation): each
# source is reprojected from its own CRS and the LAST painted wins, so source order is precedence.
# ``painted`` is what a caller reconciles a promised footprint against. A grid past the pixel
# budget REFUSES naming the spacing that fits.

from __future__ import annotations

from trid3nt.inputs.geometry import METRES_PER_DEGREE

import logging
import math
from typing import Any

from ._fetch_common import FetchError, PixelBudgetExceededError, UpstreamAPIError

logger = logging.getLogger(__name__)

__all__ = [
    "VSICURL_ENV",
    "MosaicEmpty",
    "MAX_GRID_PX",
    "target_grid",
    "mosaic",
    "painted_mosaic",
    "own_utm",
]


class MosaicEmpty(FetchError):
    """No tile painted a cell of the AOI; a row translates it into its own coverage refusal."""

    error_code = "MOSAIC_EMPTY"
    retryable = False


#: GDAL anonymous public-S3 /vsicurl/ options; the timeouts bound one request so a hung host fails the read instead of the turn; MULTIRANGE + MERGE + HTTP/2 batch the many small per-block range requests.
VSICURL_ENV = dict(
    AWS_NO_SIGN_REQUEST="YES",
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff,.vrt",
    VSI_CACHE=True,
    VSI_CACHE_SIZE="104857600",
    GDAL_HTTP_MULTIRANGE="YES",
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
    GDAL_HTTP_VERSION="2",
    GDAL_HTTP_TIMEOUT="120",
    GDAL_HTTP_CONNECTTIMEOUT="30",
    GDAL_BAND_BLOCK_CACHE="HASHSET",
)

#: Absolute cap (metres) on an elevation: any |z| at or above it is an unflagged fill sentinel, masked to NaN.
SENTINEL_ABS = 9000.0

#: Pixel budget per axis: past it the request refuses rather than coarsening.
MAX_GRID_PX = 12000


def own_utm(bbox: tuple[float, float, float, float]) -> str:
    """The UTM zone the AOI's centre falls in: the grid's CRS when the caller names none."""
    from trid3nt.inputs.geometry import utm_epsg_for

    west, south, east, north = bbox
    return f"EPSG:{utm_epsg_for((west + east) / 2.0, (south + north) / 2.0)}"


#: Metres in one degree of latitude: the length a geographic target's cell is read in.


def _metres_per_unit(target_crs: str) -> float:
    """The length of one unit of the target's axes in metres: 1 for a projected CRS, a degree of latitude for a geographic one."""
    from rasterio.crs import CRS

    return METRES_PER_DEGREE if CRS.from_user_input(target_crs).is_geographic else 1.0


def target_grid(sources: list[str], target_crs: str,
                bbox: tuple[float, float, float, float],
                resolution_m: float | None = None, *, source: str = "") -> Any:
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import transform_bounds

    west, south, east, north = bbox
    t_west, t_south, t_east, t_north = transform_bounds(
        "EPSG:4326", target_crs, west, south, east, north, densify_pts=21)
    if not (t_east > t_west and t_north > t_south):
        raise UpstreamAPIError(
            f"degenerate AOI bounds in {target_crs}: "
            f"({t_west}, {t_south}, {t_east}, {t_north})")

    finest: float | None = None
    with rasterio.Env(**VSICURL_ENV):
        for src in sources:
            try:
                with rasterio.open(src) as ds:
                    px_w, px_h = abs(ds.transform.a), abs(ds.transform.e)
                    cx = (ds.bounds.left + ds.bounds.right) / 2.0
                    cy = (ds.bounds.bottom + ds.bounds.top) / 2.0
                    rt_w, rt_s, rt_e, rt_n = transform_bounds(
                        ds.crs, target_crs, cx, cy, cx + px_w, cy + px_h,
                        densify_pts=2)
                    cell = min(abs(rt_e - rt_w), abs(rt_n - rt_s))
            except Exception as exc:  # noqa: BLE001 - skip an unreadable source
                logger.warning("tile mosaic: could not probe the cell of %s: %s",
                               src, exc)
                continue
            if cell and cell > 0 and (finest is None or cell < finest):
                finest = cell

    if finest is None or finest <= 0:
        raise MosaicEmpty(
            f"no tile of {len(sources)} stated a readable cell over {bbox!r}")
    # Cells, the bounds and the budget are in the target's own units; resolution_m and the refusal speak metres.
    per_unit = _metres_per_unit(target_crs)
    if resolution_m is not None and finest < float(resolution_m) / per_unit:
        finest = float(resolution_m) / per_unit

    # The budget is measured on the PROJECTED grid, so it holds at a UTM zone edge.
    long_axis = max(t_east - t_west, t_north - t_south)
    if int(math.ceil(long_axis / finest)) > MAX_GRID_PX:
        fits = int(math.ceil(long_axis * per_unit / MAX_GRID_PX))
        raise PixelBudgetExceededError(
            f"{source or 'this source'}: bbox={tuple(bbox)} at "
            f"resolution_m={finest * per_unit:g} needs {int(math.ceil(long_axis / finest))} "
            f"px on its long axis in {target_crs}, past the {MAX_GRID_PX} px/axis "
            f"budget. Nothing was coarsened: re-ask at resolution_m={fits} m (the "
            "finest spacing that fits this bbox) or coarser, or ask for a smaller "
            "bbox.")
    width = max(1, int(math.ceil((t_east - t_west) / finest)))
    height = max(1, int(math.ceil((t_north - t_south) / finest)))
    return from_origin(t_west, t_north, finest, finest), width, height


def _cell_m(ds: Any) -> float:
    cell = abs(ds.transform.a)
    try:
        if ds.crs is not None and ds.crs.is_geographic:
            lat = (ds.bounds.bottom + ds.bounds.top) / 2.0
            return cell * METRES_PER_DEGREE * max(math.cos(math.radians(lat)), 0.1)
    except Exception:  # noqa: BLE001
        pass
    return cell


def _windowed(ds: Any, target_cell_m: float, target_crs: str,
              bounds: tuple[float, float, float, float]) -> tuple[Any, Any]:

    # These COGs have no overviews but ARE internally tiled, so a window read pulls only the grid's blocks; it is
    # oversampled ~2x so bilinear reprojection stays clean, and a coarser source is read natively.
    import numpy as np
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window, from_bounds

    full = Window(0, 0, ds.width, ds.height)
    try:
        sw, ss, se, sn = transform_bounds(target_crs, ds.crs, *bounds, densify_pts=21)
        win = from_bounds(sw, ss, se, sn, ds.transform)
        # The window is the GRID's, each edge rounded outward and then one source cell more: the bilinear read of an
        # edge node of the grid stands on the source cells either side of it, so a window cut at the edge leaves it unmeasured.
        col0, row0 = math.floor(win.col_off) - 1, math.floor(win.row_off) - 1
        win = Window(col0, row0, math.ceil(win.col_off + win.width) + 1 - col0,
                     math.ceil(win.row_off + win.height) + 1 - row0).intersection(full)
    except Exception:  # noqa: BLE001 - fall back to the whole tile
        win = full
    if win.width < 1 or win.height < 1:
        return None, None

    native = _cell_m(ds)
    factor = 1
    if target_cell_m and native and native > 0:
        factor = max(1, int(target_cell_m / native / 2.0))
    out_h = max(1, int(win.height) // factor)
    out_w = max(1, int(win.width) // factor)
    arr = ds.read(1, window=win, out_shape=(out_h, out_w),
                  masked=True).astype("float32")
    transform = ds.window_transform(win) * rasterio.Affine.scale(
        int(win.width) / out_w, int(win.height) / out_h)
    return arr.filled(np.nan).astype("float32"), transform


def mosaic(sources: list[str], target_crs: str,
           bbox: tuple[float, float, float, float],
           resolution_m: float | None = None, *, source: str = ""
           ) -> tuple[Any, Any, str, list[bool]]:
    """Warp every source onto one grid, last-wins -> ``(array, transform, crs, painted)``; ``painted`` flags the contributing inputs."""
    return painted_mosaic(sources, target_crs, bbox, resolution_m, source=source)[:4]


def painted_mosaic(sources: list[str], target_crs: str,
                   bbox: tuple[float, float, float, float],
                   resolution_m: float | None = None, *, source: str = ""
                   ) -> tuple[Any, Any, str, list[bool], Any]:
    """:func:`mosaic` plus ``winner``, an int32 grid of the index in ``sources`` that painted each cell (-1 where none did)."""
    import numpy as np
    import rasterio
    from rasterio.warp import Resampling, reproject

    if not sources:
        raise MosaicEmpty(f"{source or 'this source'}: no tile to merge")

    dst_transform, width, height = target_grid(
        sources, target_crs, bbox, resolution_m=resolution_m, source=source)
    grid = np.full((height, width), np.nan, dtype="float32")
    painted = [False] * len(sources)
    winner = np.full((height, width), -1, dtype="int32")
    target_cell_m = abs(dst_transform.a) * _metres_per_unit(target_crs)
    grid_bounds = (dst_transform.c, dst_transform.f + dst_transform.e * height,
                   dst_transform.c + dst_transform.a * width, dst_transform.f)

    with rasterio.Env(**VSICURL_ENV):
        for index, src in enumerate(sources):
            try:
                with rasterio.open(src) as ds:
                    values, src_transform = _windowed(ds, target_cell_m, target_crs, grid_bounds)
                    if values is None:
                        continue
                    values = np.where(
                        np.abs(values) >= np.float32(SENTINEL_ABS),
                        np.float32("nan"), values)
                    src_crs = ds.crs
            except Exception as exc:  # noqa: BLE001 - skip an unreadable source
                logger.warning("tile mosaic: skipping unreadable source %s: %s",
                               src, exc)
                continue

            warped = np.full((height, width), np.nan, dtype="float32")
            reproject(source=values, destination=warped,
                      src_transform=src_transform, src_crs=src_crs,
                      dst_transform=dst_transform, dst_crs=target_crs,
                      src_nodata=np.nan, dst_nodata=np.nan,
                      resampling=Resampling.bilinear)
            valid = ~np.isnan(warped)
            if valid.any():
                grid[valid] = warped[valid]
                winner[valid] = index
                painted[index] = True

    if not any(painted):
        raise MosaicEmpty(
            f"{source or 'this source'}: every one of {len(sources)} tiles was "
            f"empty, unreadable or outside {bbox!r}")
    return grid, dst_transform, target_crs, painted, winner
