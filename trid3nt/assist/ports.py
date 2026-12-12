"""The type of a value a function takes or gives: its FORM and its MEANING.

A form is what a library states (raster, vector with a geometry, table, number). A meaning is a name from one
vocabulary of ours (the data classes and quantities our sources state: terrain, bathymetry, slope), with parents:
a consumer that requires a meaning accepts that meaning and every child of it. A function states which meaning it
takes or gives with ``typing.Annotated`` on its own signature, or in a data row when we do not own the function.
Nothing here imports a library, so a routine module can import it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Literal, get_args, get_origin

__all__ = ["Form", "Geometry", "Port", "PASSES", "PARENT", "ancestors", "is_a", "meaning", "port_of", "satisfies",
           "Raster", "Vector", "Table", "Number", "Record", "Bundle", "Point", "Polyline", "Polygon",
           "Elevation", "Terrain", "Bathymetry", "ChannelSurvey", "Hydrography", "Soil"]

Form = Literal["raster", "vector", "table", "number", "record", "bundle", "unknown"]
Geometry = Literal["point", "polyline", "polygon"]

#: Each meaning with a parent, child to parent. A name absent here is its own root.
PARENT = {
    "terrain": "elevation",
    "bathymetry": "elevation",
    "channel survey": "elevation",
}


def ancestors(meaning: str) -> tuple[str, ...]:
    """``meaning`` then each parent above it."""
    chain = [meaning]
    while chain[-1] in PARENT:
        chain.append(PARENT[chain[-1]])
    return tuple(chain)


def is_a(meaning: str, parent: str) -> bool:
    return parent in ancestors(meaning)


@dataclass(frozen=True)
class Port:
    """One input or output of a node.

    As an output, ``meaning`` is every meaning the node STATES for what it gives (a request narrows a source to
    one); empty is unknown. As an input, it is the meanings the node accepts, each with its children; empty is
    that it requires none and takes any value of the form."""

    form: Form = "unknown"
    geometry: Geometry | None = None
    meaning: frozenset[str] = frozenset()
    name: str = ""


def satisfies(given: Port, required: Port) -> bool:
    """Whether a value stated as ``given`` can feed ``required``.

    Forms match; a stated geometry matches; a required meaning is satisfied only by a producer that STATES it, or a
    child of it, for every meaning the producer states. An unknown form or meaning never satisfies a stated
    requirement, and a consumer requiring no meaning takes any value of the form."""
    return (given.form != "unknown"
            and (required.form == "unknown" or given.form == required.form)
            and (required.geometry is None or given.geometry == required.geometry)
            and (not required.meaning or bool(given.meaning)
                 and all(any(is_a(stated, accepted) for accepted in required.meaning) for stated in given.meaning)))


@dataclass(frozen=True)
class _Tag:
    """One piece of an ``Annotated`` port: a form, a geometry or a meaning."""

    kind: Literal["form", "geometry", "meaning"]
    value: str


class _Passes:
    """The mark on a function's return that it keeps the meaning of its first input."""

    def __repr__(self) -> str:
        return "PASSES"


#: ``-> Annotated[LayerURI, PASSES]``: the output states the meaning its input stated, in the form and geometry the
#: annotation gives, else the input's own. Without it a function's output meaning is unknown.
PASSES = _Passes()


def tag(kind: Literal["form", "geometry", "meaning"], value: str) -> _Tag:
    return _Tag(kind, value)


def meaning(name: str) -> _Tag:
    return _Tag("meaning", name)


Raster, Vector, Table, Number, Record, Bundle = (_Tag("form", form) for form in
                                                 ("raster", "vector", "table", "number", "record", "bundle"))
Point, Polyline, Polygon = (_Tag("geometry", geometry) for geometry in ("point", "polyline", "polygon"))
Elevation, Terrain, Bathymetry, ChannelSurvey, Hydrography, Soil = (
    meaning(name) for name in ("elevation", "terrain", "bathymetry", "channel survey", "hydrography", "soil"))


def port_of(hint: Any, name: str = "") -> tuple[Port, bool] | None:
    """The port an ``Annotated`` hint states and whether it carries ``PASSES``; ``None`` when it states no form
    and no meaning (a parameter that is an option, not a layer)."""
    if get_origin(hint) is not Annotated:
        return None
    marks = get_args(hint)[1:]
    form = next((mark.value for mark in marks if isinstance(mark, _Tag) and mark.kind == "form"), None)
    geometry = next((mark.value for mark in marks if isinstance(mark, _Tag) and mark.kind == "geometry"), None)
    meanings = frozenset(mark.value for mark in marks if isinstance(mark, _Tag) and mark.kind == "meaning")
    passes = any(mark is PASSES for mark in marks)
    if form is None and geometry is None and not meanings and not passes:
        return None
    return Port(form or "unknown", geometry, meanings, name), passes
