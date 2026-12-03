# `routines/` - operations over layers

A function over input, never a fetch: it takes a layer or a value and gives one back, useful on its own outside any
template. `merge_surfaces`, `interpolate_surface`, `drop_minor_divergences`, `mark_lake_outlets`, `condition_dem` and
`delineate_watershed` register as tools from here; every refusal is an `OpsError`.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | `OpsError`, the one typed refusal: its code, its message, its retryability. |
| `_hydrology_common.py` | The DEM conditioning, delineation and COG-write helpers the hydrology fetchers, the mesh bed and the ops share. |
| `_raster_layers.py` | The two-band coverage raster: read, stage, write, label and the source bands. |
| `condition_dem.py` | `condition_dem` - the DEM with pits, depressions and flats filled on its own grid. |
| `corpus.yaml` | The routing queries for the operations registered here. |
| `delineate_watershed.py` | `delineate_watershed` - the basin and outlet traced from the cell holding the stated point, never moved. |
| `drop_minor_divergences.py` | `drop_minor_divergences` - the flowline network without its braided side channels. |
| `interpolate_surface.py` | `interpolate_surface` - the holes of a coverage raster filled by interpolation. |
| `green_ampt_parameters.py` | Derive four Green-Ampt rasters from measured soil fractions. |
| `grid_soundings.py` | `grid_soundings` - a sparse grid of measured survey points retaining their datum and quantity. |
| `mark_lake_outlets.py` | `mark_lake_outlets` - the flowline each lake drains into, as a key a lake-to-stream mover pairs on. |
| `merge_surfaces.py` | `merge_surfaces` - ranked surfaces merged, the measured one winning where it measured. |
