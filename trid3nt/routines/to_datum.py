"""Move an elevation surface to a named vertical datum."""

from typing import Annotated, Any, Mapping

from trid3nt.entries import register_entry
from trid3nt.routines import OpsError
from trid3nt_contracts.tool_registry import AtomicToolMetadata
from trid3nt.assist.ports import Elevation, PASSES, Raster


@register_entry('routine', AtomicToolMetadata(name='to_datum', ttl_class='live-no-cache'))
def to_datum(layer: Annotated[Any, Raster, Elevation], target: str, *, offset: Any = None, at: Any = None,
             **_extra_ignored: Any) -> Annotated[Any, Raster, PASSES]:
    """Move a measured elevation or depth raster to a named vertical datum.

    Use the source's published offset, a supplied official offset record, or the offset measured
    between the two frames at the point of the layer's footprint nearest `at` (PROJ grids, NOAA VDatum, a CO-OPS station tie).
    The output states its target datum, quantity and the offset's provenance.
    """
    import tempfile
    import math

    import numpy as np
    import rasterio

    from trid3nt.inputs.geometry import source_uri
    from trid3nt.inputs.vertical_datum import DatumError, measured_offset, offset_row, onto_frame
    from trid3nt.routines._hydrology_common import _stage_uri_local, write_cog
    from trid3nt_contracts.execution import LayerURI, layer_seed

    if _extra_ignored:
        raise OpsError('TO_DATUM_ARGUMENT', 'Use the declared datum-move arguments.')
    if not isinstance(target, str) or not target.strip():
        raise OpsError('TO_DATUM_TARGET_REQUIRED', 'State the target vertical datum by name.')
    target = target.strip()
    if target == 'run':
        raise OpsError('TO_DATUM_TARGET_REQUIRED', 'Use target="run" inside a model link, or name a datum.')
    get = layer.get if isinstance(layer, Mapping) else lambda name, default=None: getattr(layer, name, default)
    quantity = get('quantity')
    if not quantity:
        raise OpsError('TO_DATUM_QUANTITY_REQUIRED', 'State whether the surface measures elevation or depth.')
    word = str(quantity).lower()
    if not (word.startswith('depth_below_datum') or 'elevation' in word):
        raise OpsError('TO_DATUM_QUANTITY_REQUIRED', 'State an elevation or a depth below the datum.')
    units = str(get('units') or '').strip().lower()
    if units not in {'m', 'metre', 'metres', 'meter', 'meters'}:
        raise OpsError('TO_DATUM_UNITS_REQUIRED', 'State the surface values in metres before moving its datum.')
    try:
        if offset is None:
            # A source publishing no shift of its own is measured: the grids, NOAA VDatum or a station tie, at the point of its footprint nearest `at`.
            offset = measured_offset(layer, target, at=at)
        given = offset_row(offset)
        if given is not None and (not given.names_frames or not given.source):
            raise OpsError('TO_DATUM_OFFSET_INVALID', 'State the measured offset record with its frames and source.')
        aligned = onto_frame(layer, target, offset=offset, code_prefix='TO_DATUM_')
    except DatumError as exc:
        raise OpsError(exc.error_code, str(exc)) from exc
    if not math.isfinite(aligned.shift_m):
        raise OpsError('TO_DATUM_OFFSET_INVALID', 'The vertical offset must be finite.')
    sign = -1 if word.startswith('depth_below_datum') else 1
    uri = source_uri(layer)
    with tempfile.TemporaryDirectory(prefix='to-datum-') as scratch:
        with rasterio.open(_stage_uri_local(str(uri), scratch, 'datum')) as src:
            values = src.read(masked=True).astype('float64').filled(np.nan)
            values[0] += sign * aligned.shift_m
            crs, transform = src.crs, src.transform
        seed = layer_seed()
        output = write_cog(values[0] if len(values) == 1 else values, crs=crs, transform=transform,
                           prefix='to_datum', seed=seed, output_dir=None, code='TO_DATUM_WRITE_FAILED',
                           nodata=float('nan'))
    from trid3nt.routines._raster_layers import RasterLayerURI, measures

    sources = get('sources')
    kind = RasterLayerURI if sources else LayerURI
    extra = ({'sources': sources, 'coverage': get('coverage') or [],
              'unmeasured_fraction': get('unmeasured_fraction') or 0.0} if sources else {})
    return kind.published('to-datum', seed=seed, name=get('name') or 'datum-aligned surface',
                              layer_type='raster', uri=output, quantity=quantity, units=get('units'),
                              vertical_datum=aligned.datum, style=get('style'), metadata_uri=get('metadata_uri'), **measures(values[0], crs, transform),
                              notes=[*(get('notes') or []), *([aligned.note] if aligned.note else [])], **extra)
