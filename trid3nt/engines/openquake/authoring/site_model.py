"""The site model a Vs30 raster makes: one row per cell of ground inside the extent.

The engine reads ``lon, lat, vs30`` rows as its sites and the value each ground-motion model scales shaking by. A cell
is a site where it holds a velocity; the grid codes ocean, ice, glacier and lake as 600 to 603, which are no velocity
and no site.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..errors import OpenquakeError

__all__ = ["NOT_GROUND", "site_model_csv"]

#: The codes the global Vs30 grid states instead of a velocity: the ocean, ice, a glacier and a lake.
NOT_GROUND = (600.0, 601.0, 602.0, 603.0)


def _lonlat(path: str) -> tuple[Any, Any]:
    """Band 1 with NaN for nothing measured, and its transform, in EPSG:4326."""
    import numpy as np
    import rasterio
    from rasterio.warp import Resampling, calculate_default_transform, reproject

    with rasterio.open(path) as src:
        data = src.read(1, masked=True).astype("float64").filled(np.nan)
        if src.crs is None:
            raise OpenquakeError("the Vs30 raster states no coordinate system, so its cells cannot be placed.",
                                 error_code="OPENQUAKE_VS30_CRS")
        if src.crs.to_epsg() == 4326:
            return data, src.transform
        transform, width, height = calculate_default_transform(src.crs, "EPSG:4326", src.width, src.height, *src.bounds)
        out = np.full((height, width), np.nan, dtype="float64")
        reproject(data, out, src_transform=src.transform, src_crs=src.crs, src_nodata=np.nan, dst_transform=transform,
                  dst_crs="EPSG:4326", dst_nodata=np.nan, resampling=Resampling.nearest)
        return out, transform


def site_model_csv(path: str, extent: Sequence[float], polygon: Mapping[str, Any] | None = None) -> tuple[str, dict[str, int]]:
    """The Vs30 raster at ``path``, the ``extent`` (west, south, east, north) and the ``polygon`` inside it, a GeoJSON Polygon or
    MultiPolygon, in longitude and latitude -> the text of ``site_model.csv`` and the count of cells it kept and dropped.

    A cell is kept when its centre stands inside the extent and the polygon and holds a finite velocity that is no code of the grid."""
    import numpy as np
    import shapely
    from shapely.geometry import box, shape

    values, transform = _lonlat(path)
    rows, cols = np.indices(values.shape)
    lon = transform.c + transform.a * (cols + 0.5)
    lat = transform.f + transform.e * (rows + 0.5)
    outline = box(*(float(v) for v in extent))
    if polygon:
        outline = outline.intersection(shape(polygon))
    inside = shapely.contains_xy(outline, lon, lat)
    finite = np.isfinite(values)
    ground = finite & ~np.isin(values, NOT_GROUND)
    kept = inside & ground
    if not kept.any():
        raise OpenquakeError(
            "the Vs30 raster holds no ground inside the extent and the domain: every cell there is water, ice or unmeasured. "
            "State an extent over land, or state sites and reference_vs30_value.", error_code="OPENQUAKE_VS30_NO_GROUND")
    order = np.lexsort((lon[kept], -lat[kept]))
    lines = ["lon,lat,vs30"] + [f"{x:.6f},{y:.6f},{v:g}" for x, y, v in
                                zip(lon[kept][order], lat[kept][order], values[kept][order])]
    return "\n".join(lines) + "\n", {"kept": int(kept.sum()), "water_or_ice": int((inside & finite & ~ground).sum()),
                                    "unmeasured": int((inside & ~finite).sum())}
