"""Declared input and result kinds for operation discovery."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Kind:
    form: Literal["unknown", "raster", "vector", "record", "bundle"] = "unknown"
    classes: frozenset[str] = frozenset()
    geometry: Literal["point", "polyline", "polygon"] | None = None


@dataclass(frozen=True)
class Operation:
    primary: Kind
    output: Kind
    secondary: tuple[tuple[str, Kind], ...] = ()


ELEVATION = Kind("raster", frozenset({"terrain", "bathymetry", "channel survey"}))
DEM = Kind("raster", frozenset({"terrain"}))
FLOWLINE = Kind("vector", frozenset({"hydrography"}), "polyline")
BASIN = Kind("vector", frozenset({"hydrography"}), "polygon")
SOIL = Kind("raster", frozenset({"soil"}))
SOUNDINGS = Kind("vector", frozenset({"bathymetry", "channel survey"}), "point")
ROUTINE_ROWS = {
    "condition_dem": ("trid3nt.routines.condition_dem", Operation(DEM, DEM)),
    "delineate_watershed": ("trid3nt.routines.delineate_watershed",
                            Operation(DEM, BASIN, (("at", Kind("vector", geometry="point")),))),
    "drop_minor_divergences": ("trid3nt.routines.drop_minor_divergences", Operation(FLOWLINE, FLOWLINE)),
    "mark_lake_outlets": ("trid3nt.routines.mark_lake_outlets",
                          Operation(FLOWLINE, FLOWLINE, (("waterbodies", BASIN),))),
    "merge_surfaces": ("trid3nt.routines.merge_surfaces",
                       Operation(ELEVATION, ELEVATION, (("other", ELEVATION),))),
    "interpolate_surface": ("trid3nt.routines.interpolate_surface", Operation(ELEVATION, ELEVATION)),
    "to_datum": ("trid3nt.routines.to_datum", Operation(ELEVATION, ELEVATION)),
    "to_elevation": ("trid3nt.routines.to_elevation", Operation(ELEVATION, ELEVATION)),
    "grid_soundings": ("trid3nt.routines.grid_soundings",
                       Operation(SOUNDINGS, Kind("raster", SOUNDINGS.classes))),
    "join_by_key": ("trid3nt.routines.join_by_key", Operation(Kind("vector"), Kind("vector"), (("other", Kind("vector")),))),
    "grid_points": ("trid3nt.routines.grid_points", Operation(Kind("vector", geometry="point"), Kind("raster"))),
    "green_ampt_parameters": ("trid3nt.routines.green_ampt_parameters", Operation(
        SOIL, Kind("bundle", frozenset({"soil"})),
        (("silt", SOIL), ("clay", SOIL), ("organic_carbon", SOIL)))),
}

ROUTINE_KINDS = {name: operation for name, (_, operation) in ROUTINE_ROWS.items()}

QGIS_KINDS = {
    "native:slope": Operation(Kind("raster"), Kind("raster")),
    "native:clip": Operation(Kind("vector", geometry="polygon"), Kind("vector", geometry="polygon"),
                             (("OVERLAY", Kind("vector", geometry="polygon")),)),
}


def declared_kind(body: dict) -> Kind:
    from trid3nt_contracts.coverage import DATA_CLASSES

    if not isinstance(body, dict) or body.keys() - {"form", "classes", "geometry"}:
        raise ValueError("Supply kind fields form, classes and geometry.")
    form = body.get("form", "unknown")
    geometry = body.get("geometry")
    classes = body.get("classes", ())
    if form not in ("unknown", "raster", "vector", "record", "bundle"):
        raise ValueError("Unknown kind form.")
    if geometry not in (None, "point", "polyline", "polygon"):
        raise ValueError("Unknown geometry.")
    if not isinstance(classes, (list, tuple)) or any(value not in DATA_CLASSES for value in classes):
        raise ValueError("Unknown data class.")
    return Kind(form, frozenset(classes), geometry)


def compatible(value: Kind, required: Kind) -> bool:
    """Screen a value against a declared need. Only stated compatible shapes pass."""
    return (value.form != "unknown"
            and (required.form == "unknown" or value.form == required.form)
            and (not required.classes or bool(value.classes) and value.classes <= required.classes)
            and (required.geometry is None or value.geometry == required.geometry))


def source_kind(name: str, data_class: str = "") -> Kind:
    from trid3nt.sources._router.registration import get_spec

    spec = get_spec(name)
    if spec is None:
        return Kind("record") if name in {"geocode_location", "lookup_precip_return_period"} else Kind()
    if spec.output.variant_by_emptiness:
        return Kind()
    classes = frozenset(row.data_class for row in spec.coverage)
    if data_class in classes:
        classes = frozenset({data_class})
    geometry = (spec.output.style or {}).get("geometry")
    return Kind(spec.output.layer_type, classes, geometry if geometry in {"point", "polyline", "polygon"} else None)


def link_kind(link) -> Kind:
    if link.kind == "fetch" and isinstance(link.action, str):
        return source_kind(link.action, link.head.options.get("data_class", ""))
    if link.kind == "pipe":
        from trid3nt.entries import CATALOGS

        for name, operation in ROUTINE_KINDS.items():
            registered = CATALOGS["routine"][name].fn
            if link.action is registered:
                upstream = link_kind(link.parent)
                return _output(operation, upstream) if compatible(upstream, operation.primary) else Kind()
    if link.kind == "qgis" and isinstance(link.action, str) and link.action in QGIS_KINDS:
        operation = QGIS_KINDS[link.action]
        upstream = link_kind(link.parent)
        return qgis_output(link.action, upstream) if compatible(upstream, operation.primary) else Kind()
    return Kind()


def _output(operation: Operation, upstream: Kind) -> Kind:
    if operation.output == operation.primary:
        return Kind(operation.output.form, upstream.classes, upstream.geometry)
    if operation.output.classes == operation.primary.classes:
        return Kind(operation.output.form, upstream.classes, operation.output.geometry)
    return operation.output


def compatible_operations(upstream: Kind, destination: Kind | None = None, *, catalog: str = "routine") -> tuple[str, ...]:
    """List operations that can read the upstream and supply the destination."""
    operations = QGIS_KINDS if catalog == "qgis" else ROUTINE_KINDS
    return tuple(name for name, operation in operations.items()
                 if compatible(upstream, operation.primary)
                 and (destination is None or compatible(qgis_output(name, upstream) if catalog == "qgis"
                                                        else _output(operation, upstream), destination)))


def qgis_output(name: str, upstream: Kind) -> Kind:
    return QGIS_KINDS[name].output if name == "native:slope" else _output(QGIS_KINDS[name], upstream)
