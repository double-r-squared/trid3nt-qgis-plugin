"""Validate the named Green-Ampt parameter bundle a soil slot reads."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from .geometry import source_uri
from .user_input import UserInputError


@dataclass(frozen=True, slots=True)
class _Soil:
    """The derived parameter rasters, by quantity (``green_ampt_hydraulic_conductivity`` and its three siblings)."""

    layers: Mapping[str, Any]

    def layer(self, quantity: str) -> Any:
        """The raster of one parameter; a quantity the soil does not carry refuses by name."""
        if quantity not in self.layers:
            raise KeyError(f"the soil carries {sorted(self.layers)}, not {quantity!r}")
        return self.layers[quantity]


def soil(value: Any, *, label: str = "soil") -> _Soil | None:
    """Read the four parameter rasters, each under its published quantity."""
    if value is None:
        return value
    expected = {"green_ampt_hydraulic_conductivity": "cm/h", "green_ampt_wetting_front_suction": "cm",
                "green_ampt_porosity": "cm3/cm3", "green_ampt_effective_porosity": "cm3/cm3"}
    if isinstance(value, Mapping):
        layers = dict(value)
    elif isinstance(value, (list, tuple)):
        layers = {layer.get("quantity") if isinstance(layer, Mapping) else getattr(layer, "quantity", None): layer
                  for layer in value}
        if len(layers) != len(value):
            layers = {}
    else:
        layers = {}
    if layers.keys() != expected.keys():
        missing = ", ".join(sorted(expected.keys() - layers.keys()))
        raise UserInputError(f"{label} needs a named Green-Ampt bundle. Missing: {missing or 'valid quantities'}.",
                             code="SOIL_BUNDLE_REQUIRED")
    import xarray as xr
    from .link_values import raster_layer

    for name, units in expected.items():
        layer = layers[name]
        if isinstance(layer, xr.DataArray):
            layer = layers[name] = raster_layer(layer)
        fields = layer if isinstance(layer, Mapping) else {"layer_type": getattr(layer, "layer_type", None),
                                                           "units": getattr(layer, "units", None)}
        uri = source_uri(layer)
        if (not isinstance(uri, (str, Path)) or not str(uri).strip()
                or fields.get("layer_type") not in (None, "raster") or fields.get("units") not in (None, units)):
            raise UserInputError(f"{label} needs a {name} raster in {units}.", code="SOIL_BUNDLE_REQUIRED")
    return _Soil(MappingProxyType(layers))
