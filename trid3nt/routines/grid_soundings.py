"""Grid survey points without adding measurements to empty cells."""

from __future__ import annotations

from typing import Annotated, Any, Mapping

from trid3nt_contracts.execution import LayerURI, layer_seed
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.entries import register_entry
from trid3nt.inputs.user_input import UserInputError
from trid3nt.settings import setting
from trid3nt.assist.ports import Bathymetry, ChannelSurvey, PASSES, Point, Raster, Vector


def _said(layer: Any, field: str) -> Any:
    return layer.get(field) if isinstance(layer, Mapping) else getattr(layer, field, None)


def gridded_soundings(layer: Any, *, label: str, code: str) -> Any:
    """A layer of soundings as a sparse raster in metres, each cell the mean of the points inside it.

    The cell is the points' own median nearest-neighbour spacing, on the UTM zone of their extent; a point's
    value is the property named by the layer's quantity (or that plus ``_m``). The raster carries the layer's
    datum, quantity and published shift so ``elevations`` reads it as it reads any surface."""
    import numpy as np
    from pyproj import Transformer
    from scipy.spatial import cKDTree

    from trid3nt.routines._hydrology_common import write_cog
    from trid3nt.routines._raster_layers import measures

    from trid3nt.inputs.geometry import GeometryReadError, flatten_features, read_geometry_doc, utm_epsg_for
    from trid3nt.inputs.run_notes import journal_note
    from trid3nt.inputs.vertical_datum import datum_of, record_datum

    try:
        doc = read_geometry_doc(layer)
    except (GeometryReadError, OSError, ValueError) as exc:
        raise UserInputError(f"the {label} is a layer of points that could not be read ({exc}).",
                             code=code) from exc
    quantity = str(_said(layer, "quantity") or "").strip()
    rows = [(g["coordinates"], p) for g, p in flatten_features(doc) if g.get("type") == "Point"]
    # A fetched layer's value is the member its source maps; one no source produced names it by its quantity.
    from trid3nt.inputs.fields import produced_by

    mapped = produced_by(layer)
    member = mapped[1].get("value") if mapped is not None else None
    field = member.field if member is not None and member.field else next(
        (name for name in (quantity, f"{quantity}_m") if quantity
         and any(p.get(name) is not None for _c, p in rows)), None)
    if field is None:
        raise UserInputError(
            f"the {label} is a layer of points naming no value to lay: its quantity is {quantity or 'unstated'} "
            "and no point carries a property of that name (or that name with _m). Hand a layer whose points "
            "state their elevation or depth under its quantity.", code="BED_SOUNDINGS_VALUE")
    from trid3nt.inputs.observation import convert

    stated = member.unit if member is not None else ""
    # A point's own unit field states what its number is counted in; a member naming none is metres.
    held = [(c[0], c[1], convert(float(p[field]), p.get(stated.field) if hasattr(stated, "field") else (stated or "m"), "m"))
            for c, p in rows if p.get(field) is not None]
    lon, lat, value = (np.array(col, dtype="float64") for col in zip(*held))
    keep = np.isfinite(value)
    lon, lat, value = lon[keep], lat[keep], value[keep]
    epsg = utm_epsg_for(float(lon.mean()), float(lat.mean()))
    x, y = Transformer.from_crs(4326, epsg, always_xy=True).transform(lon, lat)
    distinct = np.unique(np.column_stack([x, y]), axis=0)
    if len(distinct) < 2:
        raise UserInputError(
            f"the {label} holds {len(distinct)} distinct sounding(s), and a grid cell is the spacing between "
            "them: hand a survey of at least two points.", code="BED_SOUNDINGS_FEW")
    cell = float(np.median(cKDTree(distinct).query(distinct, k=2)[0][:, 1]))
    if not cell > 0.0:
        raise UserInputError(f"the {label}'s soundings have no spacing to lay a grid by.", code="BED_SOUNDINGS_FEW")
    west, north = np.floor(x.min() / cell) * cell, np.ceil(y.max() / cell) * cell
    width = int(np.floor((x.max() - west) / cell)) + 1
    height = int(np.floor((north - y.min()) / cell)) + 1
    ceiling = setting("MERGE_MAX_CELLS")
    if width * height > ceiling:
        raise UserInputError(
            f"laying the {label}'s {len(distinct)} soundings at their {cell:.3g} m spacing is {width} x {height} "
            f"= {width * height} cells, past the {ceiling}-cell ceiling (setting MERGE_MAX_CELLS).",
            code="BED_MERGE_CELLS")
    cols = np.floor((x - west) / cell).astype(int)
    row_of = np.floor((north - y) / cell).astype(int)
    index = row_of * width + cols
    total = np.bincount(index, weights=value, minlength=width * height)
    count = np.bincount(index, minlength=width * height)
    grid = np.where(count > 0, total / np.maximum(count, 1), np.nan).astype("float32").reshape(height, width)
    from rasterio.transform import from_origin

    seed = layer_seed()
    transform = from_origin(west, north, cell, cell)
    uri = write_cog(grid, crs=f"EPSG:{epsg}", transform=transform,
                    prefix="bed_soundings", seed=seed, output_dir=None,
                    code="BED_ELEVATION_WRITE_FAILED", nodata=float("nan"))
    shift = _said(layer, "datum_offset_m")
    frame_of_shift = _said(layer, "datum_offset_frame")
    journal_note(
        f"the {label} is {int(keep.sum())} soundings ({_said(layer, 'name') or 'a layer of points'}), laid "
        f"on a {cell:.3g} m grid as the mean of the points in each cell.")
    return LayerURI.published(
        "bed-soundings", seed=seed, name=str(_said(layer, "name") or "soundings"), layer_type="raster",
        uri=uri, role="primary", units="m", quantity=quantity, **measures(grid, f"EPSG:{epsg}", transform),
        vertical_datum=datum_of(layer) or record_datum(layer) or None,
        datum_offset_m=shift, datum_offset_frame=frame_of_shift, metadata_uri=_said(layer, "metadata_uri"))


_METADATA = AtomicToolMetadata(name="grid_soundings", ttl_class="live-no-cache")


@register_entry("routine", _METADATA)
def grid_soundings(layer: Annotated[Any, Vector, Point, Bathymetry, ChannelSurvey]) -> Annotated[LayerURI, Raster, PASSES]:
    """Grid survey soundings by their measured spacing, retaining datum and quantity.

    Each cell takes the mean of the measured points inside it. Empty cells
    remain nodata for a separate coverage operation.
    """
    return gridded_soundings(layer, label="soundings", code="BED_INVALID")
