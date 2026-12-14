# `trid3nt/` - the SDK

The domain: the sources and routines, the mesh front, the engines, their
templates and the runtime that fills them, the typed inputs, the format set, the store, settings and
credentials. It imports neither `trid3nt_harness` nor `trid3nt_server`: a seam
an upper package fills is a hook defined here and registered from above, and
with nothing registered nothing is emitted and nothing asks.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The package door: `case`, loaded on first use. |
| `cog.py` | The array-to-COG writer for a product made in memory: float32 DEFLATE, tiled, CRS-tagged, with a nodata; the neutral raster-format module the fetchers and the runtime write through. |
| `probe.py` | `probe_point` - every raster layer of a case read at one point. |
| `qgis.py` | The session's Processing run, its exact-source approval, the catalog entry of each Processing algorithm, and the case layer an algorithm's output becomes. |
| `qgis_corpus.yaml` | Discovery phrases for Processing IDs. |
| `qgis_headless/` | PyQGIS in its own process: the runner script, the client that runs one algorithm, and the Processing registry the inventory reads. |
| `_uri_util.py` | The layer-uri query-strip helper `probe.py` reads a published layer's object through. |
| `errors.py` | `DeclarativeError` - the base every typed failure carries its `error_code` on, below both the input layer and the template runtime. |
| `entries.py` | Lazy catalogs for sources, templates, routines and QGIS operations. |
| `entry_rows.py` | The template, routine and code-backed source declarations. |

## Subfolders

| subfolder | what lives there |
| --- | --- |
| `credentials/` | The connect handshake, and the resolver over the credential each row declares. |
| `inputs/` | Every input into the system as a typed value: a Point, an Extent and a Shape, each with one ingestion from every form a user hands it in, and the user's own file adopted as a layer. |
| `workspace/` | The SDK's own front: `case(name)` and a Model over a pinned called or copied template, declared by attribute, planned in-process by `run()`, and solved by its runner. |
| `render/` | The format set a product reaches the map in - a COG raster, a GeoJSON vector, an MDAL mesh, a chart payload - and everything it passes through on the way. |
| `assist/` | What assists a run beyond its tools: the case-script codegen, the fill policy the control plane registers, the inventory of nodes (`inventory.py`, `ports.py`) and the connections between them (`connections.py`), the ranked `search` over every catalog (`search.py`) on the one ranker (`retrieval.py`), place and time reading (`place.py`), the `pick` editor that writes a batch of decisions into case.py and plans once (`assist/pick.py`), and `tidy` (`tidy.py`). |
| `cli/` | The `trid3nt` command line: each command parses its arguments, calls one SDK function and prints. |
| `session/` | The requests a live QGIS session answers - a processing run, a provider layer - and the replies they park on; with no session bound each refuses. |
| `settings/` | The changeable judgments: one keyword dictionary, three levels (default, the user's file, the run), and the one reader every module calls. |
| `store/` | What the daemon keeps: the object store, the case documents, and the sweep over the cache. |
| `routines/` | Operations over layers: the coverage merge and interpolation, the flowline edits, and the raster and hydrology helpers they share; `OpsError` is their one refusal. |
| `tools/` | The tool registry (`TOOL_REGISTRY`, `register_tool`) and the meta tools. |
| `sources/` | The registry of sources: one declared row per fetcher, the router that executes it, and the cache shim. |
| `mesh/` | The one mesh front, which knows no engine: router, meshers, session, gate, artifact. |
| `engines/` | One package per engine: module wrappers and dictionary, authoring, the engine file the executor is specialized by. |
| `templates/` | The template library: one package per engine, one package per question over the module wrappers. |
| `runtime/` | The template runtime: the producer a row names, the fill, the skeleton and the run's records. |
| `solver/` | The one executor, which knows no engine. |

The lazy entry catalogs cover sources, templates, routines and the QGIS Processing
algorithms. The tool registry supplies callable session actions. `help(entry)`
reads catalog metadata or module keywords, and link help lists what the
connections layer reveals can follow a link.
