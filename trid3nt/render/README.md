# `render/` - the format set a product reaches the map in

Render accepts exactly what QGIS opens and nothing else: a raster as a COG, a
vector as GeoJSON, a mesh in any MDAL format with the dataset files written
beside it, a series or a profile as a chart payload. A product that is not in
the set does not arrive: the engine that produces one carries the transform that
normalizes it, beside its own module surface.

Publication is automatic: a product is published as it is made, and every
`LayerURI` bound for the client crosses one seam before it is tracked
(`layer_uri_emit.py`), and reaches a map only through the emitter a host binds
on the emission hook; the session's pipeline state is the daemon's, in
`trid3nt_server/render/`. That is
what makes the layers a run put on the canvas an auditable list rather than a
side effect. Nothing here paints a field or reshapes an engine's read - the
values are measured where they are read, and the style is the row the producer
declared beside them.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The format set, stated. |
| `charts.py` | The one Vega-Lite chart-envelope builder every chart routes through, and the `generate_chart` tool over it. |
| `display.py` | The one display interface - `show`, `chart`, `fetched`, `register_backend` - and the case's view images, `runs/<run_id>/views/<name>.png` and `data/views/<name>.png` (into the bound case store, else the case a host bound with `bind_views`). |
| `emission.py` | The emission hook: the emitter, dispatched tool and turn case a host binds around one call; unbound, every accessor answers `None` and nothing reaches a map. |
| `formats.py` | The four kinds a product arrives in, and the publish of one outputs list into layers and charts. |
| `layer_uri_emit.py` | The single seam every client-bound `LayerURI` crosses, the auto-publish of a raster on its way, and `summary_of`, the one row a case and a session both carry. |
| `mesh_display.py` | The MDAL faces: a built mesh as `.2dm`, and a derived value per node as the ASCII dataset loaded beside a mesh. |
| `presets.py` | The preset family: four data kinds, one `.qml` writer, and the range a producer measured. |
| `publish.py` | The raster publish mechanism - write the COG (the one COG writer), register it, notify. |
| `map_display.py` | The map as a display backend: a fetched input surfaced as a `role=context` layer; a host that owns a map registers it. |
| `restyle.py` | THE restyle seam, beside the presets: the user's edit of a declared style, and the `restyle_layer` tool over it. |
| `uri_registry.py` | The session-scoped layer-handle registry - one uri per layer, with the producer and, for a fetched layer, the dataset and cache key its uri addresses. |
