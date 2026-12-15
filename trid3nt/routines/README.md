# `routines/` - operations over layers

A routine takes a layer or value and gives one back, useful outside a template. The link runtime supplies an official
offset to `to_datum` where the source does not publish one. Every refusal is an `OpsError`.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | `OpsError`, the one typed refusal: its code, its message, its retryability. |
| `_hydrology_common.py` | The DEM conditioning, delineation and COG-write helpers the hydrology fetchers, the mesh bed and the ops share. |
| `_raster_layers.py` | The two-band coverage raster: read, stage, write, label and the source bands, and what a grid measures of itself. |
| `condition_dem.py` | `condition_dem` - the DEM with pits, depressions and flats filled on its own grid. |
| `corpus.yaml` | The routing queries for the operations registered here. |
| `cut.py` | `cut` - area removed from a layer: the polygons stated as cuts on it, which a domain made from it subtracts and records. |
| `delineate_watershed.py` | `delineate_watershed` - the basin and outlet traced from the cell holding the stated point, never moved. |
| `drop_minor_divergences.py` | `drop_minor_divergences` - the flowline network without its braided side channels. |
| `interpolate_surface.py` | `interpolate_surface` - the holes of a coverage raster filled by interpolation. |
| `green_ampt_parameters.py` | Derive four Green-Ampt rasters from measured soil fractions. |
| `grid_points.py` | `grid_points` - a numeric field of points summed onto a regular grid, a cell no point reached left nodata. |
| `grid_soundings.py` | `grid_soundings` - a sparse grid of measured survey points retaining their datum and quantity. |
| `mark_lake_outlets.py` | `mark_lake_outlets` - the flowline each lake drains into, as a key a lake-to-stream mover pairs on. |
| `join_by_key.py` | `join_by_key` - the fields of one layer put on the features of another by a shared key, the features keeping their own geometry. |
| `merge_surfaces.py` | `merge_surfaces` - ranked surfaces merged, the measured one winning where it measured. |
| `to_datum.py` | `to_datum` - move a raster to a named vertical datum using a published or official offset. |
| `to_elevation.py` | `to_elevation` - turn a measured depth-below-datum raster into elevation on the same datum. |
