"""One GRIDDATA statement as the array the package constructor takes.

A constant passes, one number per layer fits the DFN's own shape, and a string
names a run input whose raster is sampled at the cells - the fill's existing
"string names an input" rule, measured against the accepted mesh. A raster is read
onto the model's own frame: the unit it publishes is converted onto the sheet's
length and time units, and one that publishes none refuses. What the shape cannot
take refuses by name here rather than as an engine error inside mf6.
"""

from __future__ import annotations

import tempfile
from typing import Any, Mapping

from trid3nt.inputs.temporal import TemporalUnitsError, convert_units
from trid3nt.runtime.module import Slot

from ..errors import ModflowError

__all__ = ["METRES", "SECONDS", "field_name", "field_value", "frame_of", "leakance_of", "needs_botm", "needs_top", "place", "sample", "surface_of", "surface_pixels"]

# mf6 reads a year as 365.25 days.
SECONDS = {"seconds": 1.0, "minutes": 60.0, "hours": 3600.0, "days": 86400.0,
           "years": 31557600.0}

# mf6's length words, as the metres one of them is.
METRES = {"meters": 1.0, "feet": 0.3048, "centimeters": 0.01}

# The dimension of each keyword a template samples from a raster; any other keyword
# has none stated and refuses.
_KEYWORD_DIMENSION = {"NPF_K": "L/T", "NPF_K33": "L/T", "IC_STRT": "L",
                      "DISV_TOP": "L", "DISV_BOTM": "L", "STO_SY": "1",
                      "STO_SS": "1/L"}

# The SI unit each dimension is converted through, in the declared unit table.
_SI = {"L": "m", "L/T": "m/s", "L2/T": "m2/s", "L3/T": "m3/s"}

# What a quotient of cells is over: the dimension it yields -> numerator and denominator.
_QUOTIENT = {"L/T": ("L2/T", "L")}


def frame_of(sheet: Any) -> tuple[Any, Any]:
    """The sheet's stated ``(DISV_LENGTH_UNITS, TDIS_TIME_UNITS)`` - the frame a raster is read onto."""
    return tuple(None if sheet.filled.get(key) is None else sheet.filled[key].value
                 for key in ("DISV_LENGTH_UNITS", "TDIS_TIME_UNITS"))


def needs_top(value: Any) -> bool:
    """Whether this value is a cells statement lying below the top or read by depth under it."""
    return isinstance(value, Mapping) and value.get("cells") in ("below_top", "by_depth")


def needs_botm(value: Any) -> bool:
    """Whether this value is a cells statement read by depth against the grid's bottoms."""
    return isinstance(value, Mapping) and value.get("cells") == "by_depth"


def place(value: Any, *, slot: Slot, nlay: int, run: Mapping[str, Any],
          points: Any = None, cells: Any = None,
          utm_epsg: int | None = None, frame: Any = None,
          top: Any = None, botm: Any = None) -> Any:
    """``value`` as this ARRAY keyword's data: a constant, per-layer rows, or sampled cells.

    ``points``/``cells`` are the accepted mesh's nodes and connectivity - needed only
    where the value names a raster or carries one number per cell; ``nlay`` is the
    sheet's layer count a layered value is checked against; ``frame`` is
    ``frame_of(sheet)``, ``top`` the per-cell top a below-the-top statement lies under and
    ``botm`` the placed bottoms a by-depth statement is averaged over."""
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, Mapping):
        return _expression(value, slot=slot, nlay=nlay, points=points, cells=cells,
                           utm_epsg=utm_epsg, frame=frame, top=top, botm=botm, run=run)
    if isinstance(value, str) and _number(run.get(value)):
        return float(run[value])
    if isinstance(value, str):
        with tempfile.TemporaryDirectory(prefix="trid3nt_griddata_") as work:
            sampled = _sample(value, slot=slot, run=run, scratch=work,
                              points=points, cells=cells, utm_epsg=utm_epsg,
                              frame=frame)
        return [list(sampled) for _ in range(nlay)] if slot.layered else sampled
    if isinstance(value, (list, tuple)):
        return _sequence(list(value), slot=slot, nlay=nlay, run=run,
                         points=points, cells=cells, utm_epsg=utm_epsg,
                         frame=frame)
    raise ModflowError(
        f"{slot.keyword} states {value!r}; its value is a constant, one value "
        "per layer, or the name of a run input to sample at the cells.",
        error_code="MODFLOW_GRIDDATA_SHAPE")


def _sequence(items: list[Any], *, slot: Slot, nlay: int,
              run: Mapping[str, Any], points: Any, cells: Any,
              utm_epsg: int | None, frame: Any) -> Any:
    if not items:
        raise ModflowError(
            f"{slot.keyword} states an empty list; state a number for every "
            "layer or cell, or one input name to sample.",
            error_code="MODFLOW_GRIDDATA_SHAPE")
    if all(isinstance(item, str) for item in items):
        if not slot.layered or len(items) != nlay:
            raise _shape_refusal(slot, nlay, cells)
        with tempfile.TemporaryDirectory(prefix="trid3nt_griddata_") as work:
            layers = [_sample(name, slot=slot, run=run, scratch=work,
                              points=points, cells=cells, utm_epsg=utm_epsg,
                              frame=frame)
                      for name in items]
        if all(_number(layer) for layer in layers):
            return layers
        return [[layer] * len(cells) if _number(layer) else layer
                for layer in layers]
    if all(isinstance(item, (list, tuple)) for item in items):
        if not slot.layered or len(items) != nlay:
            raise _shape_refusal(slot, nlay, cells)
        rows = [list(row) for row in items]
        _numbers_only(slot, rows)
        _rows_fit_cells(slot, rows, cells)
        return rows
    if not all(isinstance(item, (int, float)) for item in items):
        raise ModflowError(
            f"{slot.keyword} states {items!r}; its list is numbers or, on a "
            "layered array, one input name per layer.",
            error_code="MODFLOW_GRIDDATA_SHAPE")
    if slot.layered:
        if len(items) == nlay:
            return items
        raise _shape_refusal(slot, nlay, cells)
    _fits_cells(slot, items, cells)
    return items


def _number(held: Any) -> bool:
    return isinstance(held, (int, float)) and not isinstance(held, bool)


def _sample(name: str, *, slot: Slot, run: Mapping[str, Any], scratch: str,
            points: Any, cells: Any, utm_epsg: int | None,
            frame: Any) -> Any:
    """One input's raster read at every cell centre -> the cell values; an input holding a number is that number, in the model's own units."""
    if _number(run.get(name)):
        return float(run[name])
    if name not in run:
        raise ModflowError(
            f"{slot.keyword} names {name!r}, which no input of this run is "
            "called; state an input of this run or a number.",
            error_code="MODFLOW_GRIDDATA_NO_INPUT")
    if points is None or cells is None:
        raise ModflowError(
            f"{slot.keyword} names {name!r} to sample at the cells, and this "
            "run has no accepted mesh to place the cells at.",
            error_code="MODFLOW_GRIDDATA_NO_MESH")
    return sample(run[name], label=slot.keyword, name=name, scratch=scratch,
                  points=points, cells=cells, utm_epsg=utm_epsg,
                  dimension=_dimension(slot), frame=frame)


def _dimension(slot: Slot) -> str:
    try:
        return _KEYWORD_DIMENSION[slot.identifier]
    except KeyError:
        raise ModflowError(
            f"{slot.identifier} is read from a raster, and no dimension is "
            "stated for it; the keywords a raster fills are "
            f"{', '.join(sorted(_KEYWORD_DIMENSION))}.",
            error_code="MODFLOW_UNITS_UNSTATED") from None


def field_name(value: Any, *, label: str) -> str | None:
    """The property a value ``{"field": NAME}`` reads off its feature, or None when the value is no such form."""
    if not (isinstance(value, Mapping) and "field" in value):
        return None
    if set(value) != {"field"} or not isinstance(value["field"], str) or not value["field"].strip():
        raise ModflowError(f"{label} reads a feature's property as {{\"field\": NAME}}; got {value!r}.",
                           error_code="MODFLOW_STRESS_UNSTATED")
    return value["field"].strip()


def surface_of(value: Any, *, label: str) -> Any:
    """The raster a value ``{"surface": RASTER}`` reads, or None when the value is no such form."""
    if not (isinstance(value, Mapping) and "surface" in value):
        return None
    if set(value) != {"surface"} or value["surface"] is None or isinstance(value["surface"], (bool, int, float)):
        raise ModflowError(f"{label} reads a raster as {{\"surface\": RASTER}}; got {value!r}.",
                           error_code="MODFLOW_STRESS_UNSTATED")
    return value["surface"]


def leakance_of(value: Any, *, label: str) -> float | None:
    """The leakance a value ``{"leakance": NUMBER}`` states (1 per the model's time unit), or None when the value is no such form."""
    if not (isinstance(value, Mapping) and "leakance" in value):
        return None
    held = value.get("leakance")
    if set(value) != {"leakance"} or isinstance(held, bool) or not isinstance(held, (int, float)) \
            or not 0.0 < held < float("inf"):
        raise ModflowError(f"{label} states a leakance as {{\"leakance\": NUMBER}}, a positive finite number; got {value!r}.",
                           error_code="MODFLOW_STRESS_UNSTATED")
    return float(held)


def depth_of(value: Any, *, label: str) -> float | None:
    """The depth a value ``{"depth": NUMBER}`` states (the model's length unit, below the stage), or None when the value is no such form."""
    if not (isinstance(value, Mapping) and "depth" in value):
        return None
    held = value.get("depth")
    if set(value) != {"depth"} or isinstance(held, bool) or not isinstance(held, (int, float)) \
            or not 0.0 < held < float("inf"):
        raise ModflowError(f"{label} states a depth as {{\"depth\": NUMBER}}, a positive finite number; got {value!r}.",
                           error_code="MODFLOW_STRESS_UNSTATED")
    return float(held)


def field_value(field: str, properties: Mapping[str, Any] | None, *, label: str, where: str) -> float:
    """The finite number a feature's property holds, in the model's units; a property the feature lacks or a non-number refuses by name."""
    if not properties or field not in properties:
        raise ModflowError(
            f"{label} reads the field {field!r}, and {where} carries no such property"
            + (f" (it has: {', '.join(map(str, properties))})" if properties else " (it has no properties)") + ".",
            error_code="MODFLOW_STRESS_UNSTATED")
    held = properties[field]
    if isinstance(held, bool) or not isinstance(held, (int, float)) or held != held or held in (float("inf"), float("-inf")):
        raise ModflowError(f"{label} reads the field {field!r}, and {where} holds {held!r}, not a finite number.",
                           error_code="MODFLOW_STRESS_UNSTATED")
    return held


def sample(artifact: Any, *, label: str, name: str, scratch: str, points: Any,
           cells: Any, utm_epsg: int | None, dimension: str,
           frame: Any, unmeasured: bool = False) -> list[float]:
    """A raster artifact read at the centre of every given cell, onto the model's frame; a bed reads its own surface.

    ``dimension`` is L, L/T, L2/T, L3/T, 1/L or 1 (a pure number); the artifact's own
    unit is converted onto the ``frame`` of (length, time) words, and one stating
    none, or a frame lacking what its dimension needs, refuses. A cell the raster measures
    nothing at refuses, or reads NaN where ``unmeasured`` allows it."""
    from trid3nt.inputs.bed import Bed
    from trid3nt.routines._raster_layers import read, staged

    if isinstance(artifact, Bed):
        if artifact.is_depth:
            # A bed stated as a depth is a flat surface that many metres below the run's own zero.
            return [-float(artifact.depth_m) * _factor(
                {"units": "m"}, dimension=dimension, frame=frame, label=label,
                name=name)] * len(cells)
        artifact = artifact.source
    factor = _factor(artifact, dimension=dimension, frame=frame, label=label, name=name)
    path = staged(artifact, role=name, scratch=scratch)
    values, _provenance, crs, transform = read(path)
    xs, ys = _centres(points, cells)
    if crs is not None and utm_epsg:
        from rasterio.warp import transform as warp

        xs, ys = warp(f"EPSG:{int(utm_epsg)}", crs, xs, ys)
    found = _at(values, transform=transform, xs=xs, ys=ys, label=label, name=name,
                unmeasured=unmeasured)
    return found if factor == 1.0 else [item * factor for item in found]


def surface_pixels(artifact: Any, *, label: str, name: str, scratch: str, utm_epsg: int, frame: Any) -> Any:
    """A raster artifact read once -> ``pixels(polygon)``: the values (model length) and the count of the raster's own pixels whose centres lie inside a UTM polygon, nodata pixels counted but not valued."""
    import numpy as np
    from rasterio.features import geometry_mask
    from rasterio.windows import Window, from_bounds, transform as window_transform
    from pyproj import Transformer
    from shapely.ops import transform as reproject

    from trid3nt.inputs.bed import Bed
    from trid3nt.routines._raster_layers import read, staged

    if isinstance(artifact, Bed):
        if artifact.is_depth:
            flat = -float(artifact.depth_m) * _factor({"units": "m"}, dimension="L", frame=frame, label=label, name=name)
            return lambda polygon: ([flat], 1)
        artifact = artifact.source
    factor = _factor(artifact, dimension="L", frame=frame, label=label, name=name)
    values, _provenance, crs, transform = read(staged(artifact, role=name, scratch=scratch))
    to_raster = (Transformer.from_crs(int(utm_epsg), crs, always_xy=True).transform if crs is not None else None)

    def pixels(polygon: Any) -> tuple[list[float], int]:
        shape = reproject(to_raster, polygon) if to_raster else polygon
        window = from_bounds(*shape.bounds, transform=transform)
        row0, col0 = max(int(np.floor(window.row_off)), 0), max(int(np.floor(window.col_off)), 0)
        row1 = min(int(np.ceil(window.row_off + window.height)), values.shape[0])
        col1 = min(int(np.ceil(window.col_off + window.width)), values.shape[1])
        if row1 <= row0 or col1 <= col0:
            return [], 0
        cut = Window(col0, row0, col1 - col0, row1 - row0)
        inside = geometry_mask([shape], out_shape=(row1 - row0, col1 - col0), transform=window_transform(cut, transform),
                               invert=True, all_touched=False)
        found = values[row0:row1, col0:col1][inside].astype("float64")
        measured = found[np.isfinite(found)]
        return [float(item) * factor for item in measured], int(found.size)

    return pixels


def _factor(artifact: Any, *, dimension: str, frame: Any, label: str, name: str) -> float:
    """What the artifact's published unit is multiplied by to read on the model's frame."""
    if dimension == "1":
        return 1.0
    artifact = _described(artifact)
    unit = (artifact.get("units") if isinstance(artifact, Mapping)
            else getattr(artifact, "units", None))
    if not unit or not str(unit).strip():
        raise ModflowError(
            f"{label} reads {name!r}, which publishes no unit; a raster is "
            f"converted onto the model's {dimension} and one stating none is "
            "never assumed.", error_code="MODFLOW_UNITS_UNSTATED")
    if dimension not in _SI and dimension != "1/L":
        raise ModflowError(
            f"{label} states a raster for a {dimension} quantity, and the model's "
            "frame carries no unit for it to convert onto; state a number in the "
            "units this model declares.", error_code="MODFLOW_UNITS_UNSTATED")
    length, time = frame if frame is not None else (None, None)
    metres = _stated(length, METRES, "DISV_LENGTH_UNITS", label, name)
    seconds = (_stated(time, SECONDS, "TDIS_TIME_UNITS", label, name)
               if "T" in dimension else 1.0)
    try:
        if dimension == "1/L":
            if not str(unit).strip().startswith("1/"):
                raise TemporalUnitsError(
                    f"{unit!r} is no per-length unit ('1/m', '1/ft'), so it "
                    "cannot be read as a 1/L quantity.")
            return metres / convert_units(1.0, str(unit).strip()[2:], "m")
        si = convert_units(1.0, str(unit), _SI[dimension])
    except TemporalUnitsError as refused:
        raise ModflowError(
            f"{label} reads {name!r} in {unit!r} for a {dimension} quantity: "
            f"{refused}", error_code="MODFLOW_UNITS_UNSTATED") from refused
    exponent = int(dimension[1]) if dimension[1:2].isdigit() else 1
    return si * seconds / metres ** exponent


def _stated(word: Any, table: Mapping[str, float], keyword: str, label: str,
            name: str) -> float:
    found = str(word or "unknown").strip().lower()
    if found not in table:
        raise ModflowError(
            f"{label} reads {name!r} onto the model's frame, and {keyword} is "
            f"{found!r}; state it as {', '.join(table)}.",
            error_code="MODFLOW_UNITS_UNSTATED")
    return table[found]


def _expression(value: Mapping[str, Any], *, slot: Slot, nlay: int, points: Any,
                cells: Any, utm_epsg: int | None, frame: Any, top: Any, botm: Any,
                run: Mapping[str, Any]) -> Any:
    """A cells statement - a raster, a quotient of two, a raster below the top, an elevation, or a conductivity by depth - per cell."""
    if points is None or cells is None:
        raise ModflowError(
            f"{slot.identifier} states cells to evaluate, and this run has no "
            "accepted mesh to place the cells at.",
            error_code="MODFLOW_GRIDDATA_NO_MESH")
    operation, of = value.get("cells"), value.get("of")
    dimension = _dimension(slot)

    def read(artifact: Any, kind: str, unmeasured: bool = False) -> list[float]:
        if isinstance(artifact, (int, float)) and not isinstance(artifact, bool):
            # A stated number is already in the model's own units: it holds at every cell.
            return [float(artifact)] * len(cells)
        with tempfile.TemporaryDirectory(prefix="trid3nt_griddata_") as work:
            return sample(artifact, label=slot.identifier,
                          name=_name_of(artifact), scratch=work, points=points,
                          cells=cells, utm_epsg=utm_epsg, dimension=kind,
                          frame=frame, unmeasured=unmeasured)

    if operation == "raster":
        found = read(of, dimension)
    elif operation == "layers" and slot.layered and isinstance(of, (list, tuple)) \
            and len(of) == nlay:
        # One number or raster per layer, top first: each lands on its own layer's row.
        return [read(item, dimension) for item in of]
    elif operation == "by_depth" and slot.layered and dimension == "L/T" and isinstance(of, Mapping):
        return _by_depth(slot, of, read=read, top=top, botm=botm, nlay=nlay, cells=cells,
                         vertical=str(run.get("vertical_frame") or "").strip())
    elif operation == "quotient" and dimension in _QUOTIENT and \
            isinstance(of, (list, tuple)) and len(of) == 2:
        over, under = _QUOTIENT[dimension]
        numerator = read(of[0], over)
        _transmissivity(slot, numerator)
        if isinstance(of[1], Mapping) and of[1].get("cells") == "saturated_from_surface":
            whole, water, kind = of[1]["of"]
            thickness = read(whole, under)
            _thickness(slot, thickness)
            if kind == "depth":
                depth = read(water, under)
                _depth(slot, depth, top)
            else:
                _on_vertical_frame(slot, water, reading="the water table", vertical=str(run.get("vertical_frame") or "").strip())
                heads = read(water, under)
                if top is None:
                    raise ModflowError(f"{slot.identifier} needs the model surface.", error_code="MODFLOW_LAYERING_UNSTATED")
                tops = [float(top)] * len(cells) if isinstance(top, (int, float)) else list(top)
                if len(tops) != len(cells):
                    raise ModflowError(f"{slot.identifier} needs one surface elevation per cell.", error_code="MODFLOW_LAYERING_UNSTATED")
                depth = [surface - head for surface, head in zip(tops, heads)]
            denominator = [total - max(below, 0.0) for total, below in zip(thickness, depth)]
        else:
            denominator = read(of[1], under)
        _thickness(slot, denominator)
        found = [a / b for a, b in zip(numerator, denominator)]
    elif operation == "below_top" and dimension == "L":
        # A list of depths lies at their sum: a water-table depth, then the saturated thickness under it.
        parts = [read(item, "L") for item in (of if isinstance(of, (list, tuple)) else [of])]
        if slot.identifier == "DISV_BOTM":
            _thickness(slot, parts[-1])
        if slot.identifier == "IC_STRT" or len(parts) > 1:
            _depth(slot, parts[0], top)
        return _below(slot, parts, top, nlay=nlay, cells=cells)
    elif operation == "elevation" and dimension == "L":
        # An elevation on the run's vertical frame; with a thickness beside it, the cells lie that thickness under it.
        parts = list(of) if isinstance(of, (list, tuple)) else [of]
        _on_vertical_frame(slot, parts[0], reading="the elevation", vertical=str(run.get("vertical_frame") or "").strip())
        levels = [read(item, "L") for item in parts]
        if len(levels) > 1:
            if slot.identifier == "DISV_BOTM":
                _thickness(slot, levels[-1])
            return _below(slot, levels[1:], levels[0], nlay=nlay, cells=cells)
        found = levels[0]
    else:
        raise ModflowError(
            f"{slot.identifier} states {dict(value)!r}; a cells statement is "
            "'raster' (of a raster), 'layers' (of one raster or number per layer), 'by_depth' (of a layered "
            "source's conductivities and surfaces, on a conductivity), 'quotient' (of a numerator and a "
            "denominator, on a conductivity), 'below_top' (of a raster or a list "
            "of rasters whose sum is the depth, on a length) or 'elevation' (of a raster on the run's vertical frame, "
            "or of that raster and a thickness lying under it, on a length).", error_code="MODFLOW_GRIDDATA_SHAPE")
    return [list(found) for _ in range(nlay)] if slot.layered else found


def _by_depth(slot: Slot, source: Mapping[str, Any], *, read: Any, top: Any, botm: Any, nlay: int,
              cells: Any, vertical: str) -> list[list[float]]:
    """One conductivity row per grid layer: the thickness-weighted mean of the source layers it overlaps.

    ``source`` is ``layers`` (m conductivities, top first) and ``surfaces`` (m + 1 elevations, the top of
    layer 1 then each layer's bottom). A grid layer between ``top`` (the grid's top, else the layer above's
    bottom) and its own ``botm`` takes sum(o_j K_j) / sum(o_j), o_j the overlap with source layer j; a source
    cell unmeasured at its conductivity or either surface weighs zero, and a cell overlapping none refuses."""
    import numpy as np

    layers, surfaces = source.get("layers"), source.get("surfaces")
    if not isinstance(layers, (list, tuple)) or not isinstance(surfaces, (list, tuple)) \
            or len(layers) < 1 or len(surfaces) != len(layers) + 1:
        raise ModflowError(
            f"{slot.identifier} by depth states {len(layers) if isinstance(layers, (list, tuple)) else 'no'} "
            f"layer(s) and {len(surfaces) if isinstance(surfaces, (list, tuple)) else 'no'} surface(s); "
            "m layers need m + 1 surfaces, the top of layer 1 then each layer's bottom.",
            error_code="MODFLOW_GRIDDATA_SHAPE")
    if top is None or botm is None:
        raise ModflowError(
            f"{slot.identifier} reads by depth, and this run has no placed top and bottoms to read against.",
            error_code="MODFLOW_LAYERING_UNSTATED")
    for number, surface in enumerate(surfaces):
        _on_vertical_frame(slot, surface, reading=f"by depth against surface {number}", vertical=vertical)
    ncpl = len(cells)
    conductivity = np.array([read(item, "L/T", True) for item in layers], dtype=float)
    elevation = np.array([read(item, "L", True) for item in surfaces], dtype=float)
    low = np.asarray(botm, dtype=float)
    bottoms = np.broadcast_to(low.reshape(-1, 1) if low.ndim < 2 else low, (nlay, ncpl))
    first = np.broadcast_to(np.asarray(top, dtype=float), (ncpl,))
    tops = np.vstack([first[None, :], bottoms[:-1]])
    measured = np.isfinite(conductivity) & np.isfinite(elevation[:-1]) & np.isfinite(elevation[1:])
    rows: list[list[float]] = []
    for layer in range(nlay):
        upper, lower = tops[layer], bottoms[layer]
        overlap = np.where(
            measured,
            np.maximum(0.0, np.minimum(upper, elevation[:-1]) - np.maximum(lower, elevation[1:])), 0.0)
        weight = overlap.sum(axis=0)
        if (weight <= 0.0).any():
            raise _outside_source(slot, layer + 1, weight <= 0.0, upper, lower, elevation)
        rows.append([float(item) for item in
                     (overlap * np.nan_to_num(conductivity)).sum(axis=0) / weight])
    return rows


def _on_vertical_frame(slot: Slot, surface: Any, *, reading: str, vertical: str) -> None:
    """A surface raster states the datum it counts from, and it names the run's vertical frame."""
    from trid3nt.inputs.vertical_datum import datum_of, names_frame

    if isinstance(surface, (int, float)) and not isinstance(surface, bool):
        return
    named = _name_of(surface)
    datum = datum_of(surface)
    if not vertical:
        raise ModflowError(
            f"{slot.identifier} reads {reading} ({named!r}), and the run states "
            "no vertical_frame to hold the grid's top and bottoms on.",
            error_code="MODFLOW_DATUM_UNSTATED")
    if not datum:
        raise ModflowError(
            f"{slot.identifier} reads {reading} ({named!r}), which states no "
            f"vertical datum; the grid is on {vertical}, and a surface of unstated zero is never assumed on it.",
            error_code="MODFLOW_DATUM_UNSTATED")
    if not names_frame(datum, vertical):
        raise ModflowError(
            f"{slot.identifier} reads {reading} ({named!r}) on {datum!r}, and "
            f"the grid is on {vertical}; no offset between them is applied here, so state a surface on "
            "the run's frame.", error_code="MODFLOW_DATUMS_DIFFER")


def _outside_source(slot: Slot, layer: int, none: Any, upper: Any, lower: Any,
                    elevation: Any) -> ModflowError:
    """The refusal for grid cells of one layer that overlap no measured source layer, split by where they lie."""
    import numpy as np

    source_top, source_bottom = elevation[0], elevation[-1]
    above = none & np.isfinite(source_top) & (lower >= source_top)
    below = none & ~above & np.isfinite(source_bottom) & (upper <= source_bottom)
    inactive = none & ~above & ~below
    return ModflowError(
        f"{slot.identifier} reads by depth, and layer {layer} overlaps no measured source layer at "
        f"{int(none.sum())} cell(s): {int(above.sum())} above the source's top, {int(below.sum())} below "
        f"its bottom, {int(inactive.sum())} over cells the source leaves unmeasured; a layer outside "
        "the source's range takes no neighbouring layer's value.",
        error_code="MODFLOW_GRIDDATA_OUTSIDE_SOURCE")


def _below(slot: Slot, parts: list[list[float]], top: Any, *, nlay: int, cells: Any) -> Any:
    """The cell values below the top, at the sum of ``parts``; one row, or one per layer on a layered slot.

    On a grid of several layers a DISV_BOTM splits the LAST part into equal layers under the
    others (the saturated thickness under the water table), so no layer starts above it."""
    if top is None:
        raise ModflowError(
            f"{slot.identifier} states cells below the top, and this run has "
            "no top to lie below.", error_code="MODFLOW_LAYERING_UNSTATED")
    tops = [float(top)] * len(cells) if isinstance(top, (int, float)) else list(top)
    if len(tops) != len(cells):
        raise ModflowError(
            f"{slot.identifier} lies below a top of {len(tops)} value(s) and "
            f"the accepted mesh has {len(cells)} cell(s).",
            error_code="MODFLOW_GRIDDATA_SHAPE")
    above = [sum(column) for column in zip(*parts[:-1])] or [0.0] * len(tops)
    if slot.identifier == "DISV_BOTM" and nlay > 1:
        return [[t - a - rank * d / nlay for t, a, d in zip(tops, above, parts[-1])]
                for rank in range(1, nlay + 1)]
    row = [t - a - d for t, a, d in zip(tops, above, parts[-1])]
    return [list(row) for _ in range(nlay)] if slot.layered else row


def _transmissivity(slot: Slot, transmissivity: list[float]) -> None:
    below = [item for item in transmissivity if item < 0.0]
    if below:
        raise ModflowError(
            f"{slot.identifier} reads a transmissivity below 0 at {len(below)} of {len(transmissivity)} "
            f"cell(s), the lowest {min(below):g}; a transmissivity is not negative, so it is refused as "
            "published and never clipped. State the transmissivity again.",
            error_code="MODFLOW_AQUIFER_TRANSMISSIVITY")


def _depth(slot: Slot, depth: list[float], top: Any) -> None:
    """A water table above the land surface by more than the cell's own relief is no depth to water."""
    relief = getattr(top, "relief", None)
    allowed = relief if relief is not None and len(relief) == len(depth) else [0.0] * len(depth)
    above = [-item - bound for item, bound in zip(depth, allowed) if -item > bound]
    if above:
        measured = relief is not None and len(relief) == len(depth)
        raise ModflowError(
            f"{slot.identifier} reads a water-table depth that puts the water above the land surface by more "
            f"than the cell's own relief at {len(above)} of {len(depth)} cell(s), the worst {max(above):g} "
            f"beyond it. {'The relief is the spread of the mesh bed under the cell.' if measured else 'No relief is measured here (the top is stated), so none is allowed.'}"
            " A depth to water is refused as published and never clipped; state the depth again.",
            error_code="MODFLOW_AQUIFER_DEPTH")


def _thickness(slot: Slot, thickness: list[float]) -> None:
    flat = sum(1 for item in thickness if item <= 0.0)
    if flat:
        raise ModflowError(
            f"{slot.identifier} reads a thickness that is not above zero at "
            f"{flat} of {len(thickness)} cell(s); an aquifer of no thickness "
            "has no bottom or conductivity to state.",
            error_code="MODFLOW_AQUIFER_THICKNESS")


def _described(artifact: Any) -> Any:
    """A layer named by its handle as what its producer said about it (its unit among it); any other value as is."""
    if isinstance(artifact, str):
        from trid3nt.render.uri_registry import lookup_layer_for_handle

        return lookup_layer_for_handle(artifact) or artifact
    return artifact


def _name_of(artifact: Any) -> str:
    artifact = _described(artifact)
    name = (artifact.get("name") if isinstance(artifact, Mapping)
            else getattr(artifact, "name", None))
    return str(name or "").strip() or "input"


def _at(values: Any, *, transform: Any, xs: list[float], ys: list[float],
        label: str, name: str, unmeasured: bool = False) -> list[float]:
    """The raster's value at each centre; a cell outside it or in its nodata refuses, or is NaN where ``unmeasured`` allows."""
    import numpy as np
    from rasterio.transform import rowcol

    from trid3nt.routines._raster_layers import NODATA

    rows, cols = rowcol(transform, xs, ys)
    rows = np.asarray(rows, dtype="int64")
    cols = np.asarray(cols, dtype="int64")
    inside = ((rows >= 0) & (rows < values.shape[0])
              & (cols >= 0) & (cols < values.shape[1]))
    sampled = np.where(
        inside, values[np.clip(rows, 0, values.shape[0] - 1),
                       np.clip(cols, 0, values.shape[1] - 1)], NODATA)
    blank = int(np.count_nonzero(
        ~np.isfinite(np.asarray(sampled, dtype="float64"))))
    if blank and not unmeasured:
        raise ModflowError(
            f"{label} reads {name!r} at {blank} of {len(xs)} "
            "cell(s) where the raster measures nothing - outside its extent or "
            "its nodata; a cell solved on a guessed value refuses here by name.",
            error_code="MODFLOW_GRIDDATA_UNMEASURED")
    return [float(item) for item in sampled]


def _centres(points: Any, cells: Any) -> tuple[list[float], list[float]]:
    """Every cell's centre - the mean of its own vertices, over any vertex count."""
    xs: list[float] = []
    ys: list[float] = []
    for cell in cells:
        xs.append(float(sum(float(points[v][0]) for v in cell) / len(cell)))
        ys.append(float(sum(float(points[v][1]) for v in cell) / len(cell)))
    return xs, ys


def _numbers_only(slot: Slot, rows: list[list[Any]]) -> None:
    for row in rows:
        if not all(isinstance(item, (int, float)) for item in row):
            raise ModflowError(
                f"{slot.keyword} states {rows!r}; a layered row of cells is "
                "numbers only.",
                error_code="MODFLOW_GRIDDATA_SHAPE")


def _fits_cells(slot: Slot, items: list[Any], cells: Any) -> None:
    if cells is None:
        raise ModflowError(
            f"{slot.keyword} states one number per cell, and this run has no "
            "accepted mesh to count the cells against.",
            error_code="MODFLOW_GRIDDATA_NO_MESH")
    if len(items) != len(cells):
        raise ModflowError(
            f"{slot.keyword} states {len(items)} value(s) and the accepted mesh "
            f"has {len(cells)} cell(s); one number per cell or one per layer, "
            "never a count the grid does not carry.",
            error_code="MODFLOW_GRIDDATA_SHAPE")


def _rows_fit_cells(slot: Slot, rows: list[list[Any]], cells: Any) -> None:
    if cells is None:
        raise _shape_refusal(slot, len(rows), cells)
    bad = next((row for row in rows if len(row) != len(cells)), None)
    if bad is not None:
        raise ModflowError(
            f"{slot.keyword} states a row of {len(bad)} value(s) and the "
            f"accepted mesh has {len(cells)} cell(s); a layered row is one "
            "value per cell.",
            error_code="MODFLOW_GRIDDATA_SHAPE")


def _shape_refusal(slot: Slot, nlay: int, cells: Any) -> ModflowError:
    return ModflowError(
        f"{slot.keyword} takes one value per layer ({nlay} of them)"
        + ("" if cells is None else f" or one per cell ({len(cells)})")
        + (f", and the DFN layers it: {slot.shape}" if slot.shape else "")
        + "; the stated list is neither.",
        error_code="MODFLOW_GRIDDATA_SHAPE")
