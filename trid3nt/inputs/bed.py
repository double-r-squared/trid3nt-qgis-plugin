"""Read a bed on the declared vertical frame and observe the wet cut."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from trid3nt_contracts.execution import LayerURI, layer_seed

from .coverage import Coverage, CoverageScope, GRID_REQUIRED, Shortfall, WET_HOLE, report, refuses
from .user_input import UserInputError

__all__ = ["Bed", "DEPTH", "RASTER", "bed", "elevations", "on_the_frame"]

_CODE = "BED_INVALID"

#: The two shapes an elevation source arrives in.
RASTER = "raster"
DEPTH = "depth"

#: What a surface of DEPTHS names its quantity as; a depth counts DOWN from the
#: survey's zero and a bed counts UP, so it reaches the mesh only through the flip.
_DEPTH_QUANTITY = "depth_below_datum"

#: How deep a stated depth may be. A bed stated as a depth below the free
#: surface is a flat bottom, and a number outside this is not one.
_DEPTH_RANGE_M = (0.0, 12000.0)

@dataclass(frozen=True, slots=True)
class Bed:
    """One elevation source: which shape it is, and the thing itself.

    ``source`` is the raster layer; ``depth_m`` is set only on a stated
    depth, where there is no artifact at all."""

    kind: str
    source: Any = None
    depth_m: float | None = None

    @property
    def is_depth(self) -> bool:
        return self.kind == DEPTH


def bed(value: Any, *, frame: Any = None, water: Any = None,
        label: str = "bed", code: str = _CODE, coverage_scope: CoverageScope | None = None,
        acknowledged: bool = False) -> Bed | None:
    """Read a raster, a case layer, or a stated depth in metres."""
    if isinstance(value, Bed) or value is None:
        return value
    if isinstance(value, Mapping) and "depth_m" in value:
        value = value["depth_m"]
    if isinstance(value, (list, tuple)):
        if len(value) == 1:
            value = value[0]
        else:
            raise UserInputError(f"{label} takes one surface. Lay ordered surfaces with merge_surfaces.",
                                 code="BED_EXPLICIT_MERGE_REQUIRED")
    depth = _depth(value)
    if depth is not None:
        lo, hi = _DEPTH_RANGE_M
        if not lo <= depth <= hi:
            raise UserInputError(
                f"the {label} was stated as {depth} m below the free surface, "
                f"which is outside {lo}-{hi} m. State the depth the water body "
                "actually holds, or supply a surveyed bed.", code=code)
        return Bed(kind=DEPTH, depth_m=depth)
    if isinstance(value, Mapping) and "layer" in value:
        value = value["layer"]
    held = _by_id(value)
    if _is_points(held):
        shortfall = Shortfall(GRID_REQUIRED, label, 0, 0.0, 0, scope=coverage_scope)
        report(Coverage(label, shortfall=shortfall))
        raise UserInputError(f"Grid the {label}'s survey points with grid_soundings before reading them as a bed.",
                             code=shortfall.code)
    surface = elevations(held, frame=frame, label=label, code=code)
    if water is not None:
        from trid3nt.routines._raster_layers import label_of
        from trid3nt.routines.merge_surfaces import laid

        grid = laid([surface], [label_of(held, 0)], region=water, preserve_provenance=True)
        _observe(grid, water, label, coverage_scope, acknowledged)
    return Bed(kind=RASTER, source=surface)


def _is_points(value: Any) -> bool:
    """A layer already READ as GeoJSON, or one whose file is a vector: a survey, never a surface."""
    from .geometry import artifact_class, source_uri

    return (isinstance(value, Mapping) and "type" in value) \
        or artifact_class(source_uri(value)) == "vector"


def _by_id(value: Any) -> Any:
    """A case layer named by its id, with the datum and quantity its producer stated."""
    if not isinstance(value, str):
        return value
    from trid3nt.render.uri_registry import lookup_layer_for_handle

    return lookup_layer_for_handle(value) or value


def _observe(grid: Any, water: Any, label: str, scope: CoverageScope | None, acknowledged: bool) -> None:
    """Report measured shares over the wet cut and its surrounding land."""
    import numpy as np

    from trid3nt.routines._raster_layers import FILLED, coverage, over_the_cut, percent, stated
    from trid3nt.routines.interpolate_surface import farthest
    from .run_notes import cut_coverage

    sources = list(grid.labels)
    if (grid.won == FILLED).any() and "filled" not in sources:
        sources.append("filled")
    if not water:
        reached, blank = coverage(grid.won, sources)
        text = f"Over the grid {stated(reached, blank)}"
        cut_coverage(text)
        report(Coverage(label, (text,), tuple(reached), blank))
        return
    won, wet = over_the_cut(grid.won, grid.crs, grid.transform, water)
    reached, blank = coverage(won, sources, wet)
    reached_land, ashore = coverage(won, sources, ~wet)
    said = (f"Over the WATER - the polygon the domain was cut with - {stated(reached, blank)}",
            f"Over the LAND {stated(reached_land, ashore)}")
    for line in said:
        cut_coverage(line)
    shortfall = None
    if blank:
        known = grid.within & np.isfinite(grid.values) & (grid.won < FILLED)
        shortfall = Shortfall(WET_HOLE, label, int(grid.unreached.sum()), blank,
                              farthest(grid.unreached, known),
                              accepted=acknowledged, scope=scope)
    report(Coverage(label, said, tuple(reached), blank, shortfall))
    if shortfall and refuses(shortfall):
        raise UserInputError(
            f"{percent(blank)} of the water in this domain is measured by nothing in the {label}"
            f"{_where(grid)}, a WET hole: a node standing there has no bed. "
            "Add a surface that measures it or state an interpolation link with the needed reach.", code=WET_HOLE)


def _where(grid: Any) -> str:
    """Where the cells the fill could not reach stand, in lon/lat, or "" where it reached every one."""
    import numpy as np
    from rasterio.transform import xy
    from rasterio.warp import transform as warp

    rows, cols = np.nonzero(grid.unreached)
    if not rows.size:
        return ""
    xs, ys = xy(grid.transform, [rows.min(), rows.max()], [cols.min(), cols.max()])
    lon, lat = warp(grid.crs, "EPSG:4326", list(xs), list(ys))
    return (f" (the cells past the fill's reach stand between ({min(lon):.5f}, {min(lat):.5f}) and "
            f"({max(lon):.5f}, {max(lat):.5f}))")


def _depth(value: Any) -> float | None:
    """``value`` as a stated depth, or ``None``; a bool is not a depth."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def elevations(layer: Any, *, frame: Any,
               label: str = "bed", code: str = _CODE) -> Any:
    """One surface on the RUN's vertical frame, counted UP.

    A source whose zero reaches the run's frame through nothing refuses by name:
    an invented shift would read downstream as a measurement."""
    from .vertical_datum import Alignment, DatumError, datum_of, one_datum, record_datum

    quantity = (layer.get("quantity") if isinstance(layer, Mapping)
                else getattr(layer, "quantity", None))
    depths = str(quantity or "").startswith(_DEPTH_QUANTITY)
    zero = datum_of(layer)
    if depths and not zero:
        raise UserInputError(
            f"the {label} is a surface of DEPTHS and states no zero they are "
            "counted below, so nothing can read them as the elevations a bed "
            "carries. Name a survey whose own metadata publishes its datum, or "
            "supply a bed already measured as elevations.", code=code)
    if not zero:
        # A SURFACE SOMEBODY HANDED THIS RUN states no zero of its own and stands
        # on the run's frame: checking it against a datum nobody wrote down would
        # refuse every bed a user surveyed for this question.
        return layer
    try:
        here = record_datum(layer)
        aligned = Alignment(datum=one_datum({"name": label, "vertical_datum": here},
                                            {"name": "the run's vertical frame", "vertical_datum": frame},
                                            code_prefix="BED_") if frame else here, shift_m=0.0, note="")
    except DatumError as exc:
        name = (layer.get("name") if isinstance(layer, Mapping)
                else getattr(layer, "name", None))
        surface = f"{label} {name!r}" if name and name != label else label
        reason = (f"{surface} reads on {here!r}; the run reads on {frame!r}."
                  if exc.error_code.endswith('DATUMS_DIFFER') else str(exc))
        refused = UserInputError(reason + " Apply to_datum before using this surface.", code=code)
        refused.remedies = ("to_datum",)
        refused.datum_source = layer
        refused.datum_frame = frame
        raise refused from exc
    if not (depths or aligned.shift_m):
        return layer
    _journal(label, layer, aligned, depths)
    return _flipped(layer, aligned.shift_m, aligned.datum or zero, label, code,
                    depths=depths)


def _journal(label: str, layer: Any, aligned: Any, depths: bool) -> None:
    """Say the flip and the shift on the run's journal, where a packet reader sees them."""
    from .run_notes import journal_note
    from .vertical_datum import datum_of

    zero = datum_of(layer) or "its own datum"
    counted = (f"the {label} is a surface of DEPTHS below {zero}, read as "
               f"elevations counted up from it" if depths else
               f"the {label} is a surface of elevations on {zero}")
    moved = (f"and it is {aligned.note}" if aligned.shift_m
             else f"and {zero} IS this run's frame")
    journal_note(f"{counted}, {moved}.")


def on_the_frame(values: Any, offset_m: float, *, depths: bool) -> Any:
    """One grid read on another zero: ``offset - depth``, or ``value + offset``.

    Runs on the source's OWN grid, before anything resamples it onto another."""
    import numpy as np

    return (np.float32(offset_m) - values if depths
            else values + np.float32(offset_m))


def _flipped(layer: Any, offset_m: float, frame: str, label: str,
             code: str, *, depths: bool) -> Any:
    """The same grid on the run's frame, written once as one raster."""
    import tempfile

    import numpy as np
    import rasterio
    from trid3nt.inputs.geometry import source_uri
    from trid3nt.routines._hydrology_common import (
        _stage_uri_local, write_cog)
    from trid3nt.routines._raster_layers import RasterLayerURI

    uri = str(source_uri(layer) or "").strip()
    if not uri:
        raise UserInputError(
            f"the {label} names no raster file to read ({layer!r}).", code=code)
    seed = layer_seed()
    sources = layer.get("sources") if isinstance(layer, Mapping) else getattr(layer, "sources", None)
    with tempfile.TemporaryDirectory(prefix="bed-elevation-") as scratch:
        with rasterio.open(_stage_uri_local(uri, scratch, "bed")) as src:
            read = src.read(1, masked=True).filled(np.nan).astype("float32")
            crs, transform = src.crs, src.transform
            provenance = src.read(2) if sources and src.count == 2 else None
        values = on_the_frame(read, offset_m, depths=depths)
        if provenance is not None:
            values = np.stack((values, provenance))
        written = write_cog(values, crs=crs,
                            transform=transform, prefix="bed_elevation",
                            seed=seed, output_dir=None,
                            code="BED_ELEVATION_WRITE_FAILED",
                            nodata=float("nan"))
    kind = RasterLayerURI if provenance is not None else LayerURI
    coverage = {"sources": sources} if provenance is not None else {}
    return kind.published(
        "bed-elevation", seed=seed,
        name=f"{getattr(layer, 'name', None) or 'survey'} as elevations",
        layer_type="raster", uri=written,
        style=getattr(layer, "style", None), role="primary", units="m",
        quantity="bed_elevation_m", bbox=getattr(layer, "bbox", None),
        crs_authid=getattr(layer, "crs_authid", None), vertical_datum=frame, **coverage)
