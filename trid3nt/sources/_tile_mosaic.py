"""Many georeferenced tiles onto ONE AOI grid: the shared raster-row mechanic.

Every tiled elevation row - the nearshore tiles, the regional fine tiles, the
global relief, the national bathymetric surface - reads the same way: pick the
tiles, open each over /vsicurl, window-read the AOI, reproject onto one shared
bbox-clipped grid, last source wins. Only the tile PICK is a row's own."""

# Raw heterogeneous tiles are NEVER merged directly (a mixed-CRS merge raises on orientation): each
# source is reprojected from its own CRS and the LAST painted wins, so source order is precedence.
# ``painted`` is what a caller reconciles a promised footprint against. A grid past the pixel
# budget REFUSES naming the spacing that fits. Tiles paint coarsest cell first, so where two overlap the
# finer measured cell wins. A tile whose header names a vertical frame other than the one the caller
# declares refuses by name; a header that names none is the declared frame's.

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
    "DatumMismatch",
    "MAX_GRID_PX",
    "stated_datums",
    "target_grid",
    "mosaic",
    "painted_mosaic",
    "own_utm",
]


class MosaicEmpty(FetchError):
    """No tile painted a cell of the AOI; a row translates it into its own coverage refusal."""

    error_code = "MOSAIC_EMPTY"
    retryable = False


class DatumMismatch(FetchError):
    """A tile's header names a vertical frame other than the one the caller declared."""

    error_code = "TILE_DATUM_MISMATCH"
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


def _cells(sources: list[str], target_crs: str) -> list[float | None]:
    """Each source's own cell in the target's units, ``None`` for one that would not open."""
    import rasterio
    from rasterio.warp import transform_bounds

    cells: list[float | None] = []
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
                cells.append(None)
                continue
            cells.append(cell if cell and cell > 0 else None)
    return cells


def target_grid(sources: list[str], target_crs: str,
                bbox: tuple[float, float, float, float], *, source: str = "") -> Any:
    return _grid(_cells(sources, target_crs), target_crs, bbox, source)


def _grid(cells: list[float | None], target_crs: str,
          bbox: tuple[float, float, float, float], source: str) -> Any:
    from rasterio.transform import from_origin
    from rasterio.warp import transform_bounds

    west, south, east, north = bbox
    t_west, t_south, t_east, t_north = transform_bounds(
        "EPSG:4326", target_crs, west, south, east, north, densify_pts=21)
    if not (t_east > t_west and t_north > t_south):
        raise UpstreamAPIError(
            f"degenerate AOI bounds in {target_crs}: "
            f"({t_west}, {t_south}, {t_east}, {t_north})")

    finest = min((cell for cell in cells if cell), default=None)
    if finest is None:
        raise MosaicEmpty(
            f"no tile of {len(cells)} stated a readable cell over {bbox!r}")
    # Cells, the bounds and the budget are in the target's own units; the refusal speaks metres.
    per_unit = _metres_per_unit(target_crs)

    # The budget is measured on the PROJECTED grid, so it holds at a UTM zone edge.
    long_axis = max(t_east - t_west, t_north - t_south)
    if int(math.ceil(long_axis / finest)) > MAX_GRID_PX:
        raise PixelBudgetExceededError(
            f"{source or 'this source'}: bbox={tuple(bbox)} at its native "
            f"{finest * per_unit:g} m cell needs {int(math.ceil(long_axis / finest))} "
            f"px on its long axis in {target_crs}, past the {MAX_GRID_PX} px/axis "
            f"budget. Nothing was coarsened: ask for a bbox of at most "
            f"{int(MAX_GRID_PX * finest * per_unit / 1000)} km on its long axis.")
    width = max(1, int(math.ceil((t_east - t_west) / finest)))
    height = max(1, int(math.ceil((t_north - t_south) / finest)))
    return from_origin(t_west, t_north, finest, finest), width, height


def stated_datums(ds: Any) -> list[str]:
    """What an open tile's own header says its vertical zero is.

    The vertical part of its CRS and of a ``VERTICALDATUMWKT`` tag, by name and by datum name, and the frames
    the offset fetch knows by name where its other tags mention one; ``[]`` where it states nothing."""
    import re

    from pyproj import CRS
    from pyproj.exceptions import CRSError

    from trid3nt.inputs.vertical_datum import served_frames

    tags = ds.tags() or {}
    stated: list[str] = []
    for wkt in (ds.crs.to_wkt() if ds.crs is not None else "", tags.get("VERTICALDATUMWKT", "")):
        try:
            crs = CRS.from_wkt(wkt) if wkt else None
        except CRSError:
            continue
        if crs is None:
            continue
        crs = crs.source_crs if crs.is_bound else crs
        for part in (crs.sub_crs_list if crs.is_compound else [crs]):
            if part.is_vertical:
                stated += [part.name] + ([part.datum.name] if part.datum is not None else [])
    free = re.findall(r"[a-z]+|\d+", " ".join(f"{k} {v}" for k, v in tags.items() if k != "VERTICALDATUMWKT").lower())
    for frame in served_frames():
        run = re.findall(r"[a-z]+|\d+", frame.lower())
        if any(free[i:i + len(run)] == run for i in range(len(free) - len(run) + 1)):
            stated.append(frame)
    return list(dict.fromkeys(stated))


def _check_datum(ds: Any, tile: str, declared: str) -> None:
    from trid3nt.inputs.vertical_datum import names_frame

    stated = stated_datums(ds)
    if stated and not any(names_frame(name, declared) for name in stated):
        raise DatumMismatch(
            f"{tile} states the vertical datum {' / '.join(stated)} but the record declares {declared}; "
            "refusing to merge two zeros as one surface")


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
           bbox: tuple[float, float, float, float], *, source: str = ""
           ) -> tuple[Any, Any, str, list[bool]]:
    """Warp every source onto one grid, last-wins -> ``(array, transform, crs, painted)``; ``painted`` flags the contributing inputs."""
    return painted_mosaic(sources, target_crs, bbox, source=source)[:4]


def painted_mosaic(sources: list[str], target_crs: str,
                   bbox: tuple[float, float, float, float], *, source: str = "", datum: str | None = None
                   ) -> tuple[Any, Any, str, list[bool], Any]:
    """:func:`mosaic` plus ``winner``, an int32 grid of the index in ``sources`` that painted each cell (-1 where none did).

    Tiles paint coarsest measured cell first (cells within half a percent are one resolution; ties keep their order).
    ``datum`` is the vertical frame the caller declares: a tile naming another refuses with :class:`DatumMismatch`."""
    import numpy as np
    import rasterio
    from rasterio.warp import Resampling, reproject

    if not sources:
        raise MosaicEmpty(f"{source or 'this source'}: no tile to merge")

    cells = _cells(sources, target_crs)
    dst_transform, width, height = _grid(cells, target_crs, bbox, source)
    finest = min((cell for cell in cells if cell), default=1.0)
    order = sorted(range(len(sources)), key=lambda i: -round((cells[i] or 0.0) / finest, 2))
    grid = np.full((height, width), np.nan, dtype="float32")
    painted = [False] * len(sources)
    winner = np.full((height, width), -1, dtype="int32")
    target_cell_m = abs(dst_transform.a) * _metres_per_unit(target_crs)
    grid_bounds = (dst_transform.c, dst_transform.f + dst_transform.e * height,
                   dst_transform.c + dst_transform.a * width, dst_transform.f)

    with rasterio.Env(**VSICURL_ENV):
        for index in order:
            src = sources[index]
            try:
                with rasterio.open(src) as ds:
                    if datum:
                        _check_datum(ds, src, datum)
                    values, src_transform = _windowed(ds, target_cell_m, target_crs, grid_bounds)
                    if values is None:
                        continue
                    values = np.where(
                        np.abs(values) >= np.float32(SENTINEL_ABS),
                        np.float32("nan"), values)
                    src_crs = ds.crs
            except DatumMismatch:
                raise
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
