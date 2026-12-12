"""Convert a depth-below-datum raster to elevations on the same datum."""

from typing import Annotated, Any, Mapping

from trid3nt.entries import register_entry
from trid3nt.routines import OpsError
from trid3nt_contracts.tool_registry import AtomicToolMetadata
from trid3nt.assist.ports import Elevation, PASSES, Raster


@register_entry('routine', AtomicToolMetadata(name='to_elevation', ttl_class='live-no-cache'))
def to_elevation(layer: Annotated[Any, Raster, Elevation]) -> Annotated[Any, Raster, PASSES]:
    """Convert a measured depth-below-datum raster to elevation.

    The result keeps the source datum and its provenance, and counts upward.
    """
    import tempfile

    import numpy as np
    import rasterio

    from trid3nt.inputs.geometry import source_uri
    from trid3nt.inputs.vertical_datum import datum_of
    from trid3nt.routines._hydrology_common import _stage_uri_local, write_cog
    from trid3nt.routines._raster_layers import RasterLayerURI, measures
    from trid3nt_contracts.execution import LayerURI, layer_seed

    get = layer.get if isinstance(layer, Mapping) else lambda name, default=None: getattr(layer, name, default)
    if not str(get('quantity') or '').lower().startswith('depth_below_datum'):
        raise OpsError('TO_ELEVATION_QUANTITY_REQUIRED', 'Supply a depth below a named datum.')
    if not datum_of(layer):
        raise OpsError('TO_ELEVATION_DATUM_REQUIRED', 'Name the datum the depth is measured below.')
    if str(get('units') or '').strip().lower() not in {'m', 'metre', 'metres', 'meter', 'meters'}:
        raise OpsError('TO_ELEVATION_UNITS_REQUIRED', 'State the depth values in metres.')
    uri = source_uri(layer)
    if not uri:
        raise OpsError('TO_ELEVATION_SOURCE_REQUIRED', 'Supply a depth raster.')
    sources = get('sources')
    with tempfile.TemporaryDirectory(prefix='to-elevation-') as scratch:
        with rasterio.open(_stage_uri_local(str(uri), scratch, 'depth')) as src:
            values = src.read(masked=True).astype('float32').filled(np.nan)
            values[0] = -values[0]
            crs, transform = src.crs, src.transform
        seed = layer_seed()
        output = write_cog(values[0] if len(values) == 1 else values, crs=crs, transform=transform,
                           prefix='to_elevation', seed=seed, output_dir=None,
                           code='TO_ELEVATION_WRITE_FAILED', nodata=float('nan'))
    kind = RasterLayerURI if sources else LayerURI
    extra = ({'sources': sources, 'coverage': get('coverage') or [],
              'unmeasured_fraction': get('unmeasured_fraction') or 0.0} if sources else {})
    return kind.published('to-elevation', seed=seed, name=get('name') or 'elevation surface',
                          layer_type='raster', uri=output, quantity='bed_elevation_m', units=get('units'),
                          vertical_datum=datum_of(layer), datum_offset_m=get('datum_offset_m'),
                          datum_offset_frame=get('datum_offset_frame'), style=get('style'), metadata_uri=get('metadata_uri'),
                          **measures(values[0], crs, transform),
                          notes=[*(get('notes') or []), 'Depth converted to elevation on the same datum.'], **extra)
