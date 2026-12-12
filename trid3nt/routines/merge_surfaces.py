"""``merge_surfaces`` - an ordered list of raster surfaces laid into one, the earlier handed winning every cell it measured.

A later surface paints only what the earlier left; band 2 names each cell's surface by its place, FILLED or
UNMEASURED. The grid is the finest surface's CRS and cell over the union of the surfaces and the region; the seam is
blended over MERGE_BUFFER_CELLS. It reads rasters and fetches nothing: surfaces on two zeros refuse by name.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Annotated, Any

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.inputs.geometry import METRES_PER_DEGREE
from trid3nt.inputs.user_input import UserInputError
from trid3nt.settings import setting
from trid3nt.entries import register_entry
from trid3nt.routines import OpsError
from trid3nt.routines._raster_layers import (
    FILLED, NODATA, UNMEASURED, polygons, staged)
from trid3nt.routines.interpolate_surface import inside, interpolated
from trid3nt.assist.ports import Elevation, PASSES, Raster

__all__ = ["Laid", "laid", "merge_surfaces", "published"]


@dataclass(frozen=True)
class Laid:
    """The surfaces on one grid, with values and the source of each cell."""

    values: Any
    won: Any
    crs: Any
    transform: Any
    labels: list[str]
    unreached: Any
    #: The cells inside the region, every cell where it carries none.
    within: Any = None


def _metres_per_unit(crs: Any) -> float:
    """How many metres one unit of this CRS spans; a projected CRS in feet is one no source here ships."""
    return 1.0 if crs is not None and crs.is_projected else METRES_PER_DEGREE


def _grid(sources: list[Any], region: list[Any]) -> tuple[Any, int, int, Any, float, list[Any]]:
    """The one grid every surface is read onto: the CRS and cell of the finest, over the union of what they
    cover and of the region, so water past every surface's edge is a hole the fill can reach.

    The region's lon/lat polygons come back on that CRS."""
    from rasterio.transform import from_origin
    from rasterio.warp import transform_bounds, transform_geom
    from shapely.geometry import shape

    finest = min(sources, key=lambda src: min(abs(v) for v in src.res)
                 * _metres_per_unit(src.crs))
    crs = finest.crs
    cell = min(abs(v) for v in finest.res)
    region = [transform_geom("EPSG:4326", crs, g) for g in region]
    boxes = [transform_bounds(src.crs, crs, *src.bounds, densify_pts=21) for src in sources]
    boxes += [shape(g).bounds for g in region]
    west, south = min(b[0] for b in boxes), min(b[1] for b in boxes)
    east, north = max(b[2] for b in boxes), max(b[3] for b in boxes)
    # Rounded before the ceiling: a span of exactly N cells reads N plus a float's error.
    width = max(1, int(math.ceil(round((east - west) / cell, 6))))
    height = max(1, int(math.ceil(round((north - south) / cell, 6))))
    ceiling = setting("MERGE_MAX_CELLS")
    if width * height > ceiling:
        raise UserInputError(
            f"laying the bed's surfaces at {cell * _metres_per_unit(crs):.3g} m over what they and the domain "
            f"cover is {width} x {height} = {width * height} cells, past the {ceiling}-cell ceiling (setting "
            "MERGE_MAX_CELLS). Hand surfaces that cover less ground, or coarser ones.", code="BED_MERGE_CELLS")
    return crs, width, height, from_origin(west, north, cell, cell), cell, region


def _warped(src: Any, crs: Any, width: int, height: int, transform: Any) -> Any:
    """ONE surface on the common grid, NaN where it measured nothing."""
    import numpy as np
    import rasterio
    from rasterio.warp import Resampling, reproject

    out = np.full((height, width), NODATA, dtype="float32")
    reproject(source=rasterio.band(src, 1), destination=out,
              src_transform=src.transform, src_crs=src.crs,
              dst_transform=transform, dst_crs=crs, src_nodata=src.nodata,
              dst_nodata=NODATA, resampling=Resampling[setting("MERGE_RESAMPLING")])
    return out


def _band(spans: list[tuple[float, float, str]]) -> str:
    """One population of painted values: what it spans, and which surfaces painted it."""
    return (f"{min(low for low, _high, _label in spans):.2f} to "
            f"{max(high for _low, high, _label in spans):.2f} m from "
            f"{', '.join(label for _low, _high, label in spans)}")


def _no_cliff(grids: list[Any], won: Any, labels: list[str]) -> None:
    """REFUSE a bed whose painted values split into two populations farther apart than the relief the last
    surface measures over the whole grid times MERGE_CLIFF_FACTOR.

    Such a step is two zeros that never met, and every cell is painted, so nothing downstream catches it."""
    import numpy as np

    under = grids[-1][np.isfinite(grids[-1])]
    relief = float(under.max() - under.min()) if under.size else 0.0
    spans = []
    for rank, grid in enumerate(grids):
        values = grid[won == rank]
        values = values[np.isfinite(values)]
        if values.size:
            spans.append((float(values.min()), float(values.max()), labels[rank]))
    if relief <= 0.0 or len(spans) < 2:
        return
    spans.sort()
    allowed = relief * setting("MERGE_CLIFF_FACTOR")
    for split in range(1, len(spans)):
        gap = spans[split][0] - max(high for _low, high, _label in spans[:split])
        if gap <= allowed:
            continue
        raise UserInputError(
            f"the bed splits into two populations {gap:.1f} m apart, more than the {relief:.1f} m of relief "
            f"{labels[-1]} measures here (setting MERGE_CLIFF_FACTOR): {_band(spans[:split])}, and "
            f"{_band(spans[split:])}. No ground holds that step - the surfaces were read onto zeros that never "
            "met. Hand surfaces on one frame, or ones whose zero the offset service knows.", code="BED_CLIFF")


def _seam(won: Any, ranks: int, width: int) -> Any:
    """The cells of each later surface within MERGE_BUFFER_CELLS of what the earlier ones measured.

    Blanked and interpolated, so the bed passes from one surface to the next across them."""
    import numpy as np
    from scipy.ndimage import binary_dilation

    seam = np.zeros(won.shape, dtype=bool)
    if width <= 0:
        return seam
    for rank in range(1, ranks):
        earlier = won < rank
        seam |= (won == rank) & binary_dilation(earlier, iterations=width) & ~earlier
    return seam


def laid(surfaces: list[Any], labels: list[str], *, region: Any = None,
         preserve_provenance: bool = False, buffer_cells: int | None = None,
         algorithm: str | None = None, max_distance: float | None = None) -> Laid:
    """The surfaces, in the order handed and named by ``labels``, laid into one grid -> :class:`Laid`.

    The grid extends to ``region``. A grid with no measurements refuses BED_DISJOINT,
    and a cliff refuses BED_CLIFF."""
    import tempfile
    from contextlib import ExitStack

    import numpy as np
    import rasterio

    with tempfile.TemporaryDirectory(prefix="bed-merge-") as scratch:
        paths = [staged(surface, labels[rank], scratch) for rank, surface in enumerate(surfaces)]
        with ExitStack() as opened:
            sources = [opened.enter_context(rasterio.open(path)) for path in paths]
            crs, width, height, transform, _cell, shapes = _grid(
                sources, polygons(region) if region else [])
            grids = [_warped(src, crs, width, height, transform) for src in sources]
            provenance = None
            stated = surfaces[0].get("sources") if isinstance(surfaces[0], dict) else getattr(
                surfaces[0], "sources", None)
            if preserve_provenance and len(sources) == 1 and sources[0].count == 2 and stated:
                from rasterio.warp import reproject

                provenance = np.full((height, width), UNMEASURED, dtype="uint8")
                reproject(rasterio.band(sources[0], 2), provenance, dst_transform=transform,
                          dst_crs=crs, src_nodata=UNMEASURED, dst_nodata=UNMEASURED)
    won = np.full((height, width), UNMEASURED, dtype="uint8")
    values = np.full((height, width), NODATA, dtype="float32")
    for rank, grid in enumerate(grids):
        take = (won == UNMEASURED) & np.isfinite(grid)
        values[take], won[take] = grid[take], rank
    if not int((won != UNMEASURED).sum()):
        raise UserInputError(
            f"none of the {len(surfaces)} surfaces handed the bed ({', '.join(labels)}) measured a single cell "
            "of the grid they span with the domain. Hand surfaces over the domain's ground.", code="BED_DISJOINT")
    _no_cliff(grids, won, labels)
    if len(grids) > 1:
        width = int(setting("MERGE_BUFFER_CELLS") if buffer_cells is None else buffer_cells)
        seam = _seam(won, len(grids), width)
        if seam.any():
            method = setting("FILL_ALGORITHM") if algorithm is None else algorithm
            reach = setting("FILL_MAX_DISTANCE") if max_distance is None else max_distance
            values = interpolated(values, seam, np.isfinite(values), algorithm=method, max_distance=reach)
            won[seam] = np.where(np.isfinite(values[seam]), FILLED, UNMEASURED)
    if provenance is not None:
        from ._raster_layers import sources_of

        identified = (won != UNMEASURED) & (provenance != UNMEASURED)
        won[identified] = provenance[identified]
        labels = sources_of(surfaces[0], won)
    within = inside(shapes, crs, transform, values.shape)
    return Laid(values=values, won=won, crs=crs, transform=transform,
                labels=labels, unreached=within & ~np.isfinite(values), within=within)


#: A laid surface is an elevation in metres.
_STYLE = {"kind": "continuous", "ramp": "terrain", "units": "m"}


def published(grid: Laid, *, frame: str | None, name: str, notes: list[str], kind: str = "merged",
              prefix: str = "merged") -> Any:
    """The laid grid written once as two bands -> the layer, with the share each source reached and nothing did."""
    from trid3nt_contracts.execution import layer_seed

    from trid3nt.routines._raster_layers import RasterLayerURI, coverage, measures, written

    seed = layer_seed()
    sources = [*grid.labels, "filled"]
    uri = written(grid.values, grid.won, crs=grid.crs, transform=grid.transform,
                  prefix=prefix, seed=seed, output_dir=None)
    reached, blank = coverage(grid.won, sources)
    return RasterLayerURI.published(
        kind, seed=seed, name=name,
        layer_type="raster", uri=uri, style=_STYLE, role="primary", units="m",
        quantity="elevation", **measures(grid.values, grid.crs, grid.transform),
        vertical_datum=frame, sources=sources, coverage=reached,
        unmeasured_fraction=blank, notes=notes)


def merged_layer(layers: list[Any], *, region: Any = None, name: str | None = None,
                 frame: str | None = None,
                 buffer_cells: int | None = None, algorithm: str | None = None,
                 max_distance: float | None = None) -> Any:
    """The tool's body: each surface read as elevations on its own zero, the zeros held to one, laid -> the layer."""
    from trid3nt.inputs.bed import elevations
    from trid3nt.inputs.run_notes import cut_coverage
    from trid3nt.inputs.vertical_datum import DatumError, datum_of, one_datum
    from trid3nt.routines._raster_layers import coverage, label_of, stated

    if not isinstance(layers, (list, tuple)) or not layers:
        raise OpsError("MERGE_ARGUMENT", "merge_surfaces takes an ordered list of raster layers, the first winning.")
    held = [_region(v.get("layer", v) if isinstance(v, dict) else v) for v in layers]
    surfaces = [elevations(layer, frame=frame,
                           label=f"surface {rank + 1}", code="MERGE_SURFACE") for rank, layer in enumerate(held)]
    stating = [surface for surface in surfaces if datum_of(surface)]
    try:
        frame = one_datum(*stating, code_prefix="MERGE_") if len(stating) > 1 else (
            datum_of(stating[0]) if stating else None)
    except DatumError as exc:
        frames = '; '.join(f"{label_of(layer, rank)} reads on {datum_of(layer)!r}"
                           for rank, layer in enumerate(stating))
        refused = OpsError(exc.error_code, frames + ". Apply to_datum to align the surfaces before merging.")
        refused.remedies = ("to_datum",)
        raise refused from exc
    labels = [label_of(layer, rank) for rank, layer in enumerate(held)]
    grid = laid(surfaces, labels, region=_region(region), buffer_cells=buffer_cells,
                algorithm=algorithm, max_distance=max_distance)
    notes = [_aged(held, labels)] if len(held) > 1 else []
    measured = stated(*coverage(grid.won, [*grid.labels, "filled"], grid.within))
    observation = f"Over the {'cut' if region else 'grid'} {measured}"
    notes.append(observation)
    cut_coverage(observation)
    return published(grid, frame=frame or None, name=name or f"merged ({', '.join(labels)})", notes=notes)


def _aged(surfaces: list[Any], labels: list[str]) -> str:
    from trid3nt.inputs.instant import instant_or_none
    from trid3nt.inputs.run_notes import cut_coverage

    dated, undated = [], []
    for surface, name in zip(surfaces, labels):
        stamps = [surface.get(field) if isinstance(surface, dict) else getattr(surface, field, None)
                  for field in ("reference_time", "valid_from")]
        stamp = next((day for value in stamps if (day := instant_or_none(value)) is not None), None)
        (dated.append((stamp, name)) if stamp is not None else undated.append(name))
    parts = []
    if len(dated) > 1:
        dated.sort()
        days = (dated[-1][0] - dated[0][0]).days
        parts.append(f"the surfaces were measured {days} days apart ("
                     + "; ".join(f"{name} {stamp.date().isoformat()}" for stamp, name in dated) + ")")
    elif dated:
        parts.append(f"{dated[0][1]} was measured {dated[0][0].date().isoformat()}")
    if undated:
        parts.append(f"{', '.join(undated)} state{'s' if len(undated) == 1 else ''} no instant it was measured")
    line = "Age of the bed: " + ", and ".join(parts) + "."
    cut_coverage(line)
    return line


def _region(region: Any) -> Any:
    from trid3nt.render.uri_registry import lookup_layer_for_handle

    return (lookup_layer_for_handle(region) or region) if isinstance(region, str) else region


_METADATA = AtomicToolMetadata(name="merge_surfaces", ttl_class="live-no-cache", source_class=None)


@register_entry("routine", _METADATA)
def merge_surfaces(layers: Annotated[Any, Raster, Elevation] = None, region: Any = None, name: str | None = None, *,
                   other: Annotated[Any, Raster, Elevation] = None,
                   frame: str | None = None,
                   buffer_cells: int | None = None, algorithm: str | None = None, max_distance: float | None = None,
                   **_extra_ignored: Any) -> Annotated[Any, Raster, PASSES]:
    """DERIVE: lay an ordered list of raster surfaces (beds, DEMs, bathymetry) into one, the first winning where it measured.

    ROUTING: "merge the survey with the DEM", "combine these two bathymetry rasters, the survey first", "lay the eHydro
    grid over CUDEM", "mosaic these elevation layers in this order". A new case layer; the inputs are not changed.

    `layers` is an ordered list of case layer ids (or uris) of rasters, or one raster followed by `other`. The first handed wins every cell it measured, a
    later one paints only the cells left empty. Each is read as elevations on the zero it states (a surface of depths
    counted up from its own); two surfaces stating different zeros refuse naming both - bring one onto the other's
    first with `to_datum`. `region` is an optional polygon layer id or GeoJSON the grid
    reaches over. Holes remain nodata. `buffer_cells`, `algorithm`, and `max_distance` state the optional seam blend.

    Returns a two-band raster on the finest surface's grid: band 1 the elevations, band 2 which surface valued each
    cell, with the share each surface reached and the share nothing reached. Two populations farther apart than the
    relief refuse (BED_CLIFF), and surfaces with no ground in common refuse (BED_DISJOINT).
    """
    from trid3nt.settings import entry, typed

    if 'offsets' in _extra_ignored:
        raise OpsError('MERGE_ARGUMENT', 'Move each surface with to_datum before merging.')
    originals = {"buffer_cells": ("MERGE_BUFFER_CELLS", buffer_cells), "algorithm": ("FILL_ALGORITHM", algorithm),
                 "max_distance": ("FILL_MAX_DISTANCE", max_distance)}
    try:
        blend = {arg: typed(entry(key), value) for arg, (key, value) in originals.items() if value is not None}
    except Exception as refused:  # noqa: BLE001 - the dictionary refusal identifies the invalid argument
        raise OpsError("MERGE_ARGUMENT", str(refused)) from None
    ordered = [layers, other] if other is not None else list(layers or [])
    return merged_layer(ordered, region=region, name=name, frame=frame, **blend)
