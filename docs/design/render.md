# `render/` - the format set a product reaches the map in

Render is the package that turns data into what the user sees. It accepts
exactly what QGIS opens and nothing else:

| kind | what arrives | what the map gets |
|---|---|---|
| raster | a COG in the object store, EPSG:4326; or the timed COGs of one quantity | a raster layer, styled from the declared row resolved against its own band; a timed group is one layer per frame, each carrying its `valid_from`/`valid_to` window and the group's one legend, resolved once from the first COG and set on every layer so it rides the case row |
| vector | a GeoJSON FeatureCollection in lon/lat | a vector layer written under the run prefix |
| mesh | an MDAL file (SELAFIN, 2dm, UGRID, HEC-RAS 2D HDF) plus the dataset files written beside it | a mesh layer with ONE dataset group selected, under the temporal controller |
| chart | a payload already built | the chart the dock renders, persisted under the run |

An engine whose output is not in the set carries ONE transform module beside its
module surface that normalizes it. An engine whose output is already in the set -
TELEMAC, whose result IS a SELAFIN - carries none.

Nothing under `render/` paints a field or reshapes an engine's read. The values
behind a product are measured where they are read; `dev/lint/format_set.py`
holds the boundary in both directions.

## What a TELEMAC output becomes

Which variables a run publishes is the MODULE's statement - its `MODULE_OUTPUT`
table, one row per variable with the style it draws under - and not the
template's; the door turns every row the result carries into ONE of the products
below - the temporal layer where the row varies in time, the final frame where
it does not. What a template adds is the reads it PLACES on the user's geometry.

| a primitive | the product |
|---|---|
| `field(name, t="every").animate(style=)` | the results mesh layer, painting the dataset group the result file carries for that variable, ranged over EVERY frame of the record, with the run's reference time - the moment it stated, else when its solve began - so the temporal controller scrubs the right clock |
| `field(name, t)` | the same mesh, painting a single-step group the publish wrote beside the results for that instant - what a row that does NOT vary in time publishes, at the run's final frame |
| `max_over_time(name)`, a plane of a 3D result, a variable the module DERIVES | the same, for a group no result file carries |
| `series`, `profile`, `column` | a chart payload |
| `drogues()`, a series at a station | a GeoJSON vector layer |
| an answer | a measure on the sheet, never a layer |

A derived group is written as the SMS ASCII dataset (`DATASET / BEGSCL / ND /
NC / NAME / TS`) - the least machinery MDAL reads - by
`render/mesh_display.write_ascii_dataset`, uploaded under the run prefix by the
publish, and named on the layer's `dataset_uris`. The plugin stages the
mesh and every dataset file, calls `addDatasets` on each, and only then binds
the declared group by name. A node below the read's floor is written as nothing,
so the field draws where it is visible and the basemap shows through where it is
not.

A group the RESULT FILE carries cannot be rewritten that way - the animation
plays from the engine's own SELAFIN - so the floor travels on the layer's style
row instead: the shader ranges FROM the floor and sets the colour ramp's
`clip`, and QGIS leaves every below-floor node unpainted. The packet's own GIF
renderer masks at the same edge, off the same row.

A 3D SELAFIN is NOT an MDAL mesh: MDAL rejects the file. TELEMAC-3D writes the
2D result beside it, and that file is the mesh a plane is drawn onto - the run
states it as `display_basename`.

A module may write more than one result file, and an engine's written results are
all retrievable: an output row states the keyword of the file it is read from
(`Output.file`; TELEMAC-3D rows `H` and `B` read 2D RESULT FILE, which the 3D
printout keyword never carries). The row exists where the deck names that file;
the publish seam reads it off that file and a spelling two files carry is one
layer, off the first.

## Style

A producer declares a style ROW (`kind`, `ramp`, `units`, `label`, and where the
legend is ranged from: a `center` for a diverging ramp, a `floor`, a `p<q>` cap).
The FORMAT decides which of the four preset shapes draws it; the row's range
semantics are how the producer MEASURED the range, and what the layer carries is
the range itself, as a fixed `scale` - plus, on a mesh, the `floor` the PRODUCT
measured, because the mask is still ahead of the renderer. A `p<q>` cap feeds
BOTH of those through one seam, `presets.declared_peak`: the legend's top and
the magnitude a mask edge is taken as a fraction of are the same statistic, so
a record maximum one drying node carries moves neither and a legend can never
range over a field its own mask hid. A TEMPORAL layer is ranged over every
frame of the record, never over its last frame alone: a variable that peaks and
flushes would otherwise be ranged on an empty field and paint blank. Every
product of one quantity is ranged together, so two planes of one variable read
on one ramp, and a legend end rounds AWAY from the field so no value falls
outside the range that clips against it.

There are no preset NAMES: `presets.py` closes a four-kind family (continuous
raster, classed vector-or-raster, reference outline, mesh dataset group) and
writes the `.qml` the map loads. `restyle.py` is the user's edit of a declared
row, journaled with the sentence the legend ends up saying.

## A run's outputs

There is ONE registry. `formats.publish` writes every layer it emitted onto the
run in progress, whole as a reader loads it (its CRS, dataset files, clock and
style row; the legend is resolved at emission), and `journal.build_record` carries
that list into the run's journal line as its `outputs` field. `store/journal.run_outputs(run_id)`
reads it there and nowhere else - the artifacts a row points at are
delete-on-whim and the session that saw the layers ends, while the record
outlives both.

## Files

Described one by one in `trid3nt/render/README.md`.

## Invariants

- A "modeled" envelope with empty layers NEVER reads status=ok (the honesty floor).
- The SDK emits through its emission hook (`trid3nt/render/emission.py`): the
  daemon's emitter binds it around each call, and with nothing bound a product
  is still written and recorded onto its run and reaches no map.
- Input layers surface via `purpose=` on router fetches, never hand-emitted: the router is the door, and it hands a
  fetched layer to the registered display (`trid3nt/render/display.py`) when the `DISPLAY_FETCHED` setting is on
  (default on; a run states `settings: DISPLAY_FETCHED` to change it). A fetcher returns data and never emits.
- There is one display interface, `trid3nt/render/display.py`: `show`, `chart`, `fetched` and `register_backend`.
  The matplotlib backend (`trid3nt/workspace/view.py`) is registered by default, so a script shows inline with
  nothing else registered; the daemon registers the map backend (`render/map_display.py`) when `trid3nt_server.render`
  imports. `Result.show` goes through it.
- Every display a run publishes is also drawn as a PNG into the case, `runs/<run_id>/views/<name>.png` (the layer's
  id, or the chart's quantity), by the matplotlib backend on Agg at most 800 x 600 pixels: a raster is read at most
  1024 pixels on its long side, a mesh draws at most 200,000 faces, a vector at most 50,000 features. A name is
  replaced on a repeat and a restyle of a run's layer redraws its view. A display with no run (a fetched input at the fill, `Result.show`, a notebook show) writes its PNG, by the same bounds, into the bound case as `data/views/<name>.png`, replaced on a re-fill - the case store a fill binds, else the case a host binds for its views (`bind_views`; a chat turn binds its case folder) - and with neither it writes none. A view
  that cannot be drawn is logged and never fails the run; nothing pushes a view into the model's context.
- A run's stages, dispatch, progress, notes and warnings are `RunEvent`s that every emission site also writes to the run's
  log (`runs/<run_id>/log.jsonl`) through `trid3nt/workspace/runs.py`: `substep` records each stage, the solver its
  dispatch, progress and terminal, `journal_note` each note. The log never depends on a receiver being bound.
- Publication is automatic: a product is published as it is made, and there is no
  verb for showing one. The un-emit is a visibility flip on a row the canvas
  already holds.
- MemoryFile-backed raster reads keep the file alive for the dataset lifetime
  (orphaning is GC-timing corruption).
- A layer reaches the model as a short minted handle, never a store path.
- A user's restyle overrides the declared style field by field; a field the user did not state keeps the declaration.
- A step that ends red states a typed code and a sentence; a run never stops silently.
