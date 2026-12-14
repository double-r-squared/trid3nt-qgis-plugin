"""Typed alternatives for the aquifer's canonical inputs."""

from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict


class _Measure(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)
    value: Any

    def __init__(self, value: Any):
        super().__init__(value=value)


class Transmissivity(_Measure):
    """A transmissivity to divide by saturated thickness on the model grid."""


class DepthBelowSurface(_Measure):
    """A water-table depth to subtract from the model-grid land surface."""


class ThicknessBelowSurface(_Measure):
    """An aquifer thickness measured down from the land surface."""


def typed(value: Any) -> Any:
    if isinstance(value, Mapping):
        for name, form in (("transmissivity", Transmissivity), ("depth_below_surface", DepthBelowSurface),
                           ("thickness_below_surface", ThicknessBelowSurface)):
            if set(value) == {name}:
                return form(value[name])
    return value


def wire(value: Any) -> Any:
    for name, form in (("transmissivity", Transmissivity), ("depth_below_surface", DepthBelowSurface),
                       ("thickness_below_surface", ThicknessBelowSurface)):
        if isinstance(value, form):
            return {name: value.value}
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return str(value)


def aquifer(value: Any, *, label: str = "") -> Any:
    """Read a canonical value or one explicitly typed alternative."""
    return typed(value)


def _pair(layers: Any, *, surfaces: Any) -> dict[str, Any]:
    return {"layers": layers, "surfaces": surfaces}


def _pair_surfaces(surfaces: Any, *, layers: Any) -> dict[str, Any]:
    return {"layers": layers, "surfaces": surfaces}


def layered_conductivity(layers: Any, surfaces: Any) -> Any:
    """Keep the layer values and their surfaces as one conductivity input."""
    from .chain import Link
    from .input import Find
    from trid3nt.errors import DeclarationError

    if any(isinstance(value, Find) or isinstance(value, Link) and value.kind == "find"
           for value in (layers, surfaces)):
        raise DeclarationError("Choose each source with find(...).fetch(k).", error_code="CASE_CHOICE_RANK")
    if isinstance(layers, Link):
        return layers.pipe(_pair, surfaces=surfaces)
    if isinstance(surfaces, Link):
        return surfaces.pipe(_pair_surfaces, layers=layers)
    return _pair(layers, surfaces=surfaces)
