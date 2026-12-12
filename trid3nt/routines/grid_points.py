"""Sum a measured value of points onto a regular grid."""

from __future__ import annotations

from typing import Annotated, Any, Mapping

from trid3nt_contracts.execution import LayerURI, layer_seed
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.entries import register_entry
from trid3nt.routines import OpsError
from trid3nt.settings import setting
from trid3nt.assist.ports import Point, Raster, Vector

_METADATA = AtomicToolMetadata(name="grid_points", ttl_class="live-no-cache")

#: A sum over points has no scale of its own: it spans decades, so the picture reads it on a log scale and leaves empty cells blank.
_STYLE = {"kind": "continuous", "ramp": "purples", "scale": {"transform": "log"}, "floor": 0}


@register_entry("routine", _METADATA)
def grid_points(layer: Annotated[Any, Vector, Point], *, field: str, cell: float,
                bounds: Any) -> Annotated[LayerURI, Raster]:
    """Sum the numeric `field` of a layer of points onto a regular grid of `cell` degrees over `bounds` (west, south, east, north).

    Every point inside the bounds adds its value to the cell holding it, as the layer states it, in the layer's own EPSG:4326 positions
    (a point is never warped or moved); a cell no point reached is nodata. Counting points is summing `1`: state a field that holds it.
    Use for an energy, count or mass density of point detections: lightning group energy, spill reports, sample masses.
    """
    import numpy as np
    from rasterio.enums import MergeAlg
    from rasterio.features import rasterize
    from rasterio.transform import from_origin

    from trid3nt.inputs.geometry import GeometryReadError, flatten_features, read_geometry_doc
    from trid3nt.routines._hydrology_common import write_cog
    from trid3nt.routines._raster_layers import measures

    get = layer.get if isinstance(layer, Mapping) else lambda name, default=None: getattr(layer, name, default)
    try:
        west, south, east, north = (float(v) for v in bounds)
        cell = float(cell)
    except (TypeError, ValueError) as exc:
        raise OpsError("GRID_POINTS_ARGUMENT", "State bounds as (west, south, east, north) and cell as a number of degrees.") from exc
    if not (cell > 0 and west < east and south < north):
        raise OpsError("GRID_POINTS_ARGUMENT", "The bounds must span an area and the cell must be positive.")
    try:
        doc = read_geometry_doc(layer)
    except (GeometryReadError, OSError, ValueError) as exc:
        raise OpsError("GRID_POINTS_INPUT", f"the layer of points could not be read ({exc}).") from exc
    rows = [(g["coordinates"], p) for g, p in flatten_features(doc) if g.get("type") == "Point"]
    if not rows or not any(p.get(field) is not None for _c, p in rows):
        raise OpsError("GRID_POINTS_FIELD", f"no point of the layer carries a value in {field!r}: name a numeric field the points hold.")
    width, height = int(np.ceil((east - west) / cell)), int(np.ceil((north - south) / cell))
    ceiling = setting("MERGE_MAX_CELLS")
    if width * height > ceiling:
        raise OpsError("GRID_POINTS_CELLS", f"{width} x {height} cells is past the {ceiling}-cell ceiling (setting MERGE_MAX_CELLS): state a coarser cell or narrower bounds.")
    transform = from_origin(west, north, cell, cell)
    held = [((c[0], c[1]), float(p[field])) for c, p in rows
            if p.get(field) is not None and west <= c[0] < east and south <= c[1] < north and np.isfinite(float(p[field]))]
    if not held:
        raise OpsError("GRID_POINTS_EMPTY", f"no point holding {field!r} lies inside the bounds.")
    shapes = [({"type": "Point", "coordinates": xy}, value) for xy, value in held]
    kwargs = dict(out_shape=(height, width), transform=transform, merge_alg=MergeAlg.add, dtype="float64")
    total = rasterize(shapes, fill=0.0, **kwargs)
    reached = rasterize([(s, 1.0) for s, _v in shapes], fill=0.0, **kwargs)
    grid = np.where(reached > 0, total, np.nan).astype("float32")
    seed = layer_seed()
    uri = write_cog(grid, crs="EPSG:4326", transform=transform, prefix="grid_points", seed=seed, output_dir=None,
                    code="GRID_POINTS_WRITE_FAILED", nodata=float("nan"))
    return LayerURI.published(
        "grid-points", seed=seed, name=f"{get('name') or 'points'}: {field} per {cell:g} degree cell", layer_type="raster",
        uri=uri, role="primary", style=_STYLE, metadata_uri=get("metadata_uri"), **measures(grid, "EPSG:4326", transform))
