"""Condition one elevation raster by filling pits, depressions and flats.

The input stays unchanged. The conditioned raster carries the input grid, units
and vertical datum, so later operations can use the same terrain surface.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from typing import Annotated, Any

import numpy as np

from trid3nt_contracts.execution import LayerURI, layer_seed
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.inputs.geometry import source_uri
from trid3nt.routines import OpsError
from trid3nt.routines._hydrology_common import write_cog, write_conditioned_dem
from trid3nt.routines._raster_layers import measures
from trid3nt.entries import register_entry
from trid3nt.assist.ports import PASSES, Raster, Terrain

__all__ = ["conditioned_dem", "condition_dem"]

def _layer(dem: Any) -> Any:
    """Resolve a case layer handle before reading its raster."""
    if isinstance(dem, str):
        from trid3nt.render.uri_registry import lookup_layer_for_handle

        return lookup_layer_for_handle(dem) or dem
    return dem


def _said(layer: Any, field: str) -> Any:
    return layer.get(field) if isinstance(layer, Mapping) else getattr(layer, field, None)


def conditioned_dem(dem: Any, *, output_dir: str | None = None) -> LayerURI:
    """Fill terrain sinks and flats, then publish a raster on the input grid."""
    from trid3nt.routines._hydrology_common import _stage_uri_local

    held = _layer(dem)
    uri = str(source_uri(held) or "").strip()
    if not uri:
        raise OpsError("CONDITION_DEM_ARGUMENT", "condition_dem takes a DEM layer or raster uri.")
    try:
        with tempfile.TemporaryDirectory(prefix="condition-dem-") as scratch:
            local = _stage_uri_local(uri, scratch, "dem")
            conditioned = os.path.join(scratch, "conditioned.tif")
            write_conditioned_dem(local, conditioned, dtype=None)
            import rasterio

            with rasterio.open(conditioned) as src:
                values = src.read(1)
                crs, transform, nodata = src.crs, src.transform, src.nodata
            seed = layer_seed()
            out_uri = write_cog(
                values, crs=crs, transform=transform, prefix="conditioned_dem",
                seed=seed, output_dir=output_dir, code="CONDITION_DEM_WRITE_FAILED",
                nodata=nodata,
            )
    except OpsError:
        raise
    except Exception as exc:  # noqa: BLE001 - the refusal names the DEM operation
        raise OpsError("CONDITION_DEM_FAILED", f"condition_dem could not read or condition the DEM ({exc}).") from exc
    return LayerURI.published(
        "conditioned-dem", seed=seed,
        name=f"{_said(held, 'name') or 'DEM'} conditioned",
        layer_type="raster", uri=out_uri, style=_said(held, "style"), role="primary",
        units=_said(held, "units"), quantity=_said(held, "quantity"),
        vertical_datum=_said(held, "vertical_datum"), metadata_uri=_said(held, "metadata_uri"),
        **measures(values.astype("float64") if nodata is None else np.where(values == nodata, np.nan, values), crs, transform),
        notes=["Pits, depressions and flats conditioned with pysheds."],
    )


_METADATA = AtomicToolMetadata(name="condition_dem", ttl_class="live-no-cache", source_class=None)


@register_entry("routine", _METADATA)
def condition_dem(dem: Annotated[Any, Raster, Terrain] = None, **_extra_ignored: Any) -> Annotated[LayerURI, PASSES]:
    """CONDITION a DEM by filling pits, depressions and flats before flow analysis.

    ROUTING: "condition this elevation model", "fill terrain sinks before tracing flow", "prepare this DEM for watershed delineation". The input is not changed; a new raster layer is returned.

    `dem` is a raster layer id or uri. Its CRS, grid, elevation values outside conditioning, units and vertical datum are retained. This operation fetches nothing.

    Returns the conditioned elevation raster on the input grid. A missing or unreadable raster and a failed conditioning or write refuse with a typed error.
    """
    return conditioned_dem(dem)
