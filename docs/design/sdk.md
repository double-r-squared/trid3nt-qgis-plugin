# The SDK front - a case and its models

`trid3nt.case(path)` and a `Model` over one template declaration, used from plain Python with no daemon, no
harness, no server and no object store; each run starts a small runner of its own. The code is `trid3nt/workspace/`; the fill and the run under it are the template
runtime's own (`docs/design/workflows.md`).

## The object

    from trid3nt import case
    c = case("dye-l1")                 # the folder dye-l1 under the case root, opened or created
    m = c.model('telemac_dye_release', release=(lon, lat), spill_duration_s=1800, DURATION=1800.0)
    m.FRICTION_COEFFICIENT = 35        # checked on set
    plan = m.run(plan=True)            # inspect plan.form for input verdicts, the checklist of every open slot and the checked deck
    result = m.run()                   # a Result with the solve or the items that stopped it

- `case.<template>(**values)` makes a Model over any registered template; each value is set as an attribute is.
- `c.model("telemac2d", **values)` opens a bare TELEMAC model. The same form works for `telemac3d`,
  `artemis`, `tomawac`, `mf6_gwf`, `epanet`, `geoclaw`, and `pestpp`. The case-owned Python declaration form
  takes a path under `templates/`.
- An attribute is a name through the workflow's ONE lookup (`Workflow.input`): a template input by its own
  name, an engine keyword by its identifier or its lowercase alias (`m.friction_coefficient`), the dictionary's
  spaced name by item (`m["FRICTION COEFFICIENT"]`), and a coupled body by its module word
  (`m.waqtel.WATER_DENSITY` is `m["waqtel: WATER_DENSITY"]`; the module words are `Workflow.bodies()`).

- A set runs the input's own accept - `Keyword.accept` (type, choices, arity, bounds, the box, a module's
  lock), `Input.accept` (a value's range), the shape check of a row - and raises that input's typed refusal at
  the line; the value held before stays. `None` unstates a value, except on an input declaring `empty_allowed`,
  where it states an absence. Input resolution and file ingestion begin at
  `run()`. A script that only declares a model performs neither.
- Reading a name gives the value in force: the model's, else the template's, else the module dictionary's
  own. `repr(m)` lists each with its origin.
- The model version hashes its template pin, stated inputs, keywords, link declarations and strictness.

## From zero and existing engine files

For a bare model, state the native keywords and use `files={deck_name: source}` for native assets.
`run()` reads a declared TELEMAC `steering="river.cas"` through the engine dictionary and copies its
local inputs into the case. For MODFLOW `simulation="mfsim.nam"`, it loads the native package graph
through FloPy, retaining its grid and external files. The fill labels imported values
with origin `file`. In chat the same entries take staged object URIs. MODFLOW takes a ZIP with
`mfsim.nam` at its root, so package paths resolve together. `c.model("epanet", inp="net.inp", DURATION="48:00")`
solves a supplied EPANET network, its stated keywords overriding the file's keyword sections (`docs/design/epanet.md`).
`c.model("openquake", **job_ini_keywords)` runs an OpenQuake scenario from the engine's own job.ini keywords, `files={...}` carrying the
rupture and site files a job names (`docs/design/openquake.md`).

To attach a TELEMAC body, supply `coupling=[{"module": "waqtel", "process": process}]` and state its
keywords on `m.waqtel`. Use `steering` on the body declaration to change its generated steering name,
which is `waqtel.cas` for WAQTEL. The module and any required process come from the caller.

## Run and plan

- `m.run()` resolves the model's declarations, beginning with the domain. Where the inputs are ready it
  prepares and checks the deck, then launches under the case's runner. A refused input or deck check stops
  before solving. `m.run(plan=True)` stops after planning even when the deck is ready, and returns a checklist of every open slot
  (`docs/design/workflows.md`, "The plan's checklist").
- Both return a `Result`. `result.form` reports each input's verdict, coverage, and any checked `deck` with its
  staged file hashes. An open item carries a typed `result.code` and `result.sentence` with its remedy. A solve
  reports `run_id`, the typed published `value` and the journal `record`. A runner error uses the same code and
  sentence fields. Programming faults still raise.
- `m.run(settings={"LOCAL_CORES": 2})` states run-level settings through the existing typed settings dictionary.
- `m.run(until_step=100, until_time="6h", time_limit="10min")` limits a
  segment by its own step count, the absolute model clock, and runner wall time;
  the first reached wins. Engines refuse controls they cannot apply. An
  until-limited segment is not a finished run, but its products are published.
  `m.initial_state = c.runs[-1].state()` continues a compatible segment at its
  saved instant. State is available for until-limited and natural ends only;
  a state whose file is no longer held refuses. State retention is separate
  from run execution.
- STALENESS. A written deck is solved only while it is current: the model's `version` is the one the fill was made
  at, the model's row of the case's lock (what each input read, the template's version, the mesh key and the deck
  hash) is the one the fill left, and every staged file still hashes to the deck's sha256. No clock is read. A set
  that changes a value changes the version; another fill of the same template in the case rewrites the row. A deck
  that is not current is dropped, its staged copy removed, and the run fills again - mesh, settle and deck - before
  it solves. A deck is solved once. A model run again unchanged - the same version and deck sha256 - re-attaches to
  its run while that run is under way and returns it once it finished complete when explicit run settings
  also agree, printing `nothing changed since run
  <id>; change an input to re-solve`; there is no re-solve flag. PEST++ stages the first selected tool at fill. Later
  stages write their own decks when their inputs are known.
- The run's record names `template`, `case`, `model` (the template a model was made over) and `version`; a call
  through the daemon records its template and the turn's case, and no model or version. Each recorded output is
  the layer whole as a reader loads it, so a run read back off its record loads as the map would load it.

## The runner

An SDK solve is detached. `m.run()` plans in the caller's process, then hands the deck to a runner it starts in
a session of its own (`trid3nt/workspace/runner.py`: `start`, `serve`), and waits on the run's lease and log. The
runner is the chat's supervisor (`run_child`): it starts a child interpreter that solves the handed deck in the case
(`solve`), relays the child's events, bounds the run by its `time_limit` and stops it on a cancel. The handoff -
the case root, the template the model was made over, the deck pickled against it, the settings the run states with
the person's binding over them, `LOCAL_CORES`, `time_limit`, `EPHEMERAL` and `EPHEMERAL_BEATS` - is held under
`cache/runner/<run_id>.handoff` until the runner reads it, and what the runner prints goes to
`cache/runner/<run_id>.out`. The child loads the template again from the pin the case holds (`Case._pinned`), so a
deck that does not pickle refuses `SCRIPT_HANDOFF_FAILED` before any runner starts.

- THE LEASE. `runs/<run_id>/runner.json` holds the runner's pid and beat (every two seconds), the model version and
  deck sha256 it solves, whether it is ephemeral and, once it ends, its status - `complete`, `refused`, `stopped`
  or `died` - with the code and sentence it ended on. A run is under way while its lease says so and its runner is up
  and beating. The run's value and record are the last `complete` event of its log; a value of a kind the log has no
  form for reads `None`, its record intact.
- WAITING. The waiter prints the log's new events as far as `VERBOSE` says. An interrupt (Ctrl-C, a cancelled
  notebook cell) stops the waiting, never the run, and says `stopped waiting on run <id>; it goes on: m.run() again
  re-attaches, and case.runs.cancel('<id>') stops it`; the interrupt is raised again. A runner that ends with no
  outcome fails the wait `RUNNER_DIED`.
- CANCEL. `c.runs.cancel(run_id, force=False)` stops a run from outside the script that started it -> the solver's
  `Cancelled(run_id, reason, strength)` once it has ended: the reason (`USER_STOP`) and strength are written beside
  the lease (`cancel.json`), the runner is signalled, and its child stops the container with them (graceful lets the
  engine stop itself and keep what it wrote, `force` kills it); the waiter's `m.run()` returns a `Result` whose code
  is the reason. A run whose runner is gone has its container stopped by name - a killed `docker run` client leaves
  its container running. A run the case never started refuses `RUN_UNKNOWN`.
- BUDGET AND EPHEMERAL. A stated `time_limit` stops the run gracefully once it passes, its reason
  `SCRIPT_TIME_BUDGET`. With `EPHEMERAL` on (off by default) the waiter beats the lease (`caller.beat`) and a run whose
  waiter misses `EPHEMERAL_BEATS` beats stops gracefully, its reason `ephemeral_lapsed`.
- A RUNNING LOOP. `run()` and a study's stages run their coroutine on a private loop in a worker thread with
  the caller's context copied when a loop is already running in the calling thread (a notebook cell); an interrupt
  cancels it there and is raised in the caller once it has ended.
- THE PERSON'S BINDING. What the person bound around `run()` (`bind_run`, e.g. `VERBOSE` 2) is held as
  theirs (`bind_person`) and stated over the run's own statements, through the fill and into the runner.

The case lock's read-modify-write (`Lock.edited`, every `save`) holds an exclusive file lock on `.trid3nt.lock.hold`
in the case, so the runner's child and the caller never lose each other's rows.

## Notebook view

`result.show()` returns matplotlib figures for the run's recorded layers and chart
payloads. `trid3nt.view(layer_or_record, root=case.root)` opens a specific layer
or record. Spatial axes carry the layer CRS and scalar fields use the published
style and legend. Pass `mesh=True` for triangle edges or `frame=` to choose a
mesh dataset frame. `result.charts` reads the run's persisted chart payloads by
name for reuse in proof packets or other renderers. Use matplotlib's Agg backend to save figures without a display.
`show` goes through the display interface (`trid3nt/render/display.py`), whose default backend is matplotlib; a run's
displays are also written as PNGs under `runs/<run_id>/views/` in its case, and the inputs a fill fetches and a `show` outside a run as `data/views/<name>.png` (render.md).

## The run log and VERBOSE

Every run writes ONE log into its case, `runs/<run_id>/log.jsonl`, a `RunEvent` per line (`trid3nt/workspace/run_messages.py`:
`kind`, `args`, `at`), whoever runs it: the plain SDK, the chat child and the daemon's own launch (`trid3nt/workspace/runs.py`).
The kinds are `checked`, `stage-start`, `stage-end`, `dispatch`, `progress`, `terminal`, `chart`, `review`, `note`,
`warning`, `complete`, `stopped` and `refused`. The log is always written and never filtered. A log opened before the run
has an id (the fill) holds its events in memory and is written once the run is named, by its staged deck, its dispatch or
its record; a process that takes the run on continues the log the object already holds, and a launch that hands the run
to a child closes its own log first. A note the run says twice is one event.

The chat relay and the printer read the same events. The printer shows a run in the caller's own process as it goes
(`[trid3nt] <line>` on stdout), as far as the `VERBOSE` setting says: 0 the result and refusals, 1 also stages, dispatch,
terminal, warnings and notes, 2 also every progress step with the engine's own words. `VERBOSE` is a user-level setting
a run can override through its settings binding; it filters the printer only. A daemon or a run's child prints nothing.
`c.runs.log(run_id, level=2)` reads a run's events back at or below a level; a run the case holds no log for refuses
(`RUN_LOG_MISSING`).

## Help

`m.help()` lists every input and every keyword the model states, each with its value in force,
its origin and a one-line description. `m.help(name)` returns the full description from the
source the model itself reads: an input's own text, or the engine dictionary's entry for a
keyword. `c.help()` lists the registered templates and bare
entries the case can open, each with its routing summary; `c.help(name)` returns that entry's
routing prose. An unknown name refuses by name with the nearest names as hints.

## The case is a directory

    <case>/
      trid3nt.lock          what every run read, pinned; what each model ran
      data/<sha256>.<ext>   fetched objects and values, supplied files, held Python declarations
      templates/<name>.py   case-owned Python template declarations
      runs/<run_id>/        what a run wrote, in today's formats; log.jsonl its events; runs/run_journal.jsonl the records
      versions/<v>.lock     the lock as it stood when model version <v> ran
      cache/                the fetch cache, the staged decks (cache/<engine>/<run_id>/) and the meshes

- `case(path)` opens or creates the directory; a bare name is that folder under the case root (the `CASES_ROOT`
  setting, default `$TRID3NT_HOME/cases`), a path opens that directory wherever it is. Its name is the `case` its
  records carry. The directory is the whole truth: a run needs no object store, and the case moves whole - every
  path it records is relative to it.
- ONE FOLDER PER CASE. `case.json` in the folder records the case's id (a ULID), title, creation and update times
  and the area it is about; opening a directory through `case()` writes it when absent. The folder is named by the
  title (a number follows a name already taken), and `trid3nt/workspace/cases.py` is the only list of cases:
  `create_case`, `list_cases`, `find_case`/`get_case` (by id), `rename_case` (retitles and moves the folder, refused
  `CASE_RUN_LIVE` while one of its runs is under way), `set_case_bbox`, `delete_case` (removes the folder),
  `case_overview` (the models, the runs of its journal and the script, read off the folder) and `export_case`
  (`Case.export(dest)`): one zip of every kept file at its path under the folder's name, never `cache/`, a served
  case packed first. Unzipped anywhere, `case(path)` opens it and replays it. The plugin and the daemon list, open,
  rename and delete cases through these functions; the daemon keeps only what is not the case - chat rows, the
  session record, charts, and the map's loaded layers and `L<n>` handle map (`case_state`) - by the id the folder
  records.
- THE FILESYSTEM BACKEND. `trid3nt/store/objects.py` `FileStore` is the object store over one directory: the
  calls every run makes (`put_object`, `get_object`, `head_object`, `list_objects_v2` and its paginator,
  `download_file`, `upload_file`, `delete_object(s)`), `s3://<bucket>/<key>` standing at `<case>/<bucket>/<key>`
  for the case's own buckets `data`, `runs`, `cache`, a missing object raising S3's own `ClientError`. A fill or
  run of a model binds it for its task (`bind_store`, a context variable): `client()` answers with it,
  `runs_bucket()` is `runs`, `cache_bucket()` is `cache`, `work_dir()` is `cache/work`, and the journal is
  `runs/run_journal.jsonl`. The binding crosses into the mesh build's child with the other bound variables, and
  the solve's supervisor thread runs in the launch's context. The daemon binds the case folder of each turn, tool dispatch and door request that names a case (`bind_case_store`), and
  the chat run's child binds the same folder before the reviewed script runs, so a daemon run writes its products where an SDK
  run does; a task with no case folder bound has no store but the optional linked one.
- THE SOLVE. A local-docker solve already reaches the store only from this process: the launch reads the staged
  manifest and copies each staged input into the run directory, the container sees only that directory
  (`--network none`), and the supervisor writes the outputs and `completion.json` back through the store. So
  under a case the box reads `cache/` and writes `runs/<run_id>/`, and no worker changes.
- A read under `data/` checks the file's sha256 against its name on every read (`DIGEST_MISMATCH`).
- Each record names what it read and wrote by its path relative to the case (`runs/<run_id>/<file>`).

- THE SERVE SEAM. A layer's `s3://<data|runs|cache>/<key>` names a file of the case folder. The daemon's case door answers
  `GET /api/case-file?case_id=&path=<bucket>/<key>` with that file and its byte ranges; the plugin reads every layer through
  it with `/vsicurl`, so a client needs no store endpoint or credentials. The case folder is the only store of a daemon run;
  an object store serves a case only when it is linked.

## What a layer keeps of its source

- A layer is a `LayerURI` and a pointer. `metadata_uri` names the JSON the cache wrote beside the data
  (`<key>.provenance.json`): the items an AOI read used, each exactly as the source returned it, with the
  footprint each painted from, or the one response description a single-request source answered with. Nothing is
  renamed or parsed out of it, and a source returning nothing about itself points at none. It is written with the
  data and replayed on every hit; an object cached without it is a miss. A layer derived from fetched data does not
  copy it forward: the derived layer states what it measures, and the source's sidecar stays with the source's layer.
- What a layer says of itself is MEASURED off its data after every operation that writes a grid - the fetch door, merge,
  interpolation, conditioning, a datum or elevation move, soundings gridded, the green-ampt parameters, a QGIS output:
  `coverage_fraction` (the share of the asked area whose cells hold a value; the grid's own where no area was asked),
  `resolution_m` (the cell's north-south length), `bbox` and `crs_authid` (`routines/_raster_layers.measures`). An
  operation declares only what no grid states: `vertical_datum`, `units`.
- Where the used tiles of a mosaic overlap inside the AOI, the sidecar's `item_index` names `<key>.items.tif`, written
  beside it on the data's grid: each cell is the index into `items` of the tile that painted it (the raster's nodata where none did).
  Tiles that do not overlap write none and the footprints answer. The index uses uint16 or, when needed to keep
  nodata distinct from every item, uint32.
- `trid3nt/sources/metadata.py` reads it: `sidecar(layer)` returns the JSON, `item_at(layer, lon, lat)` the item the
  index raster says painted the point, else the items whose footprint holds it. A source states layer fields over the router's own only through its envelope hook
  (`name`, `layer_id`, `legend`, `notes`, `units`, `reference_time`), never through a result model.

## The lock

- A fetch is read through the lock (`trid3nt/workspace/lock.py`): the router's pin hook (`router.bind_pin`), bound
  by the case, answers every fetch of the task. A new request (its source and arguments, the router's controls
  left out) is fetched once; every object its value names is copied to `data/<sha256>.<ext>` and the value,
  each such uri written as its `data/` copy, is pinned as `data/<sha256>.json`. The value the fill receives is
  read back off the pin, so the first run reads exactly what each replay reads.
- A request the lock holds is answered from its pinned files, each checked against its sha256; a file that is
  gone is fetched again by that request and refused `DIGEST_MISMATCH` where its bytes differ. Nothing is pinned
  by the cache key: the lock pins what was read.
- OUTSIDE DATA. A row stated as a local file, an http(s) URL or an s3 URI is copied into `data/` at the set,
  and the slot gets its case uri (`s3://data/<sha256>.<ext>`). A shapefile, several files, refuses.
  A case-owned routine output is pinned the same way, including a URI carried inside a stated layer record;
  a standalone script check and the solve runner read the same pinned bytes as the plan.
- `trid3nt.lock` holds `fetched` (each pin by request key: source, request, uri, sha256, files) and, per
  model identity, the model's row: `template` (name, the sha256 of its template module), `model` (the version), `inputs`
  (per input read off a pinned object: source, request, uri, sha256), and after a run `mesh` (the content key),
  `deck` (the sha256 of each staged file by its name in the run directory, and one over them all) and `images`
  (each engine's image, the id docker held it under and the digest it launched, off `completion.json`). The fill writes
  the pins, the row, its mesh and its deck; the run adds the images and keeps the lock under `versions/<version>.lock`. A lock read
  back and written again is the same bytes.
- A moment stated as `now` is the clock of each fill, so a deck that states it is not the same deck twice. A
  TELEMAC geometry file is titled by its mesh's content key (a supplied mesh, which no recipe keys, by its own
  id), so a mesh built again stages the same `domain.slf`. MODFLOW decks carry no FloPy header, which stamps the
  clock of the write.

## Packed and served

- `c.link("s3://bucket/prefix")` uploads every file of the case but `cache/` at its path relative to the case,
  reads each back checked, and writes every pinned uri as its served key; the lock names the store (`served`).
- `c.pack()` brings every pinned file the directory lacks from the served store, each checked against its
  sha256, and writes every uri relative to the case again. A replay of a served case reads a missing pin from the
  store the same way.

## Refusals

- `DIGEST_MISMATCH` - a pinned file whose bytes are not the ones pinned, read in the directory or from the store.
- `ENGINE_IMAGE_MISSING` - the launch asks docker for the engine's image (`LocalSolverSpec.image`) before it
  starts; an image docker does not hold refuses naming it and the command that builds it today. The id of the
  image that ran is on `completion.json`.
- The lock's `images` maps each engine image tag to the `repo@sha256:...` docker resolved it to, pinned the first time
  the staged check or a launch needs it. The staged check and every launch run that digest, never the tag, and a replay
  of the case launches the pinned one; a digest docker no longer holds refuses `ENGINE_IMAGE_MISSING` naming the pin,
  with no pull and no fallback to the tag.
- `RUN_UNSTATED` - unattended, an input that takes a finished run of this case, left unstated where the case
  holds several, refuses with the run ids as its remedies; a person is offered them on a gate (one of a list). A
  value the fill derives deterministically is still taken and warned, labeled.

## What loads when

Each subsystem loads when it is used. `import trid3nt` and `from trid3nt import case` load the front and no engine; a
model over a template loads that template's engine and nothing of the others. The tool registry names every tool when
`trid3nt.tools` imports - the registration rows and the source rows on the sources tree - and imports a tool's module
when the tool is first read; one source loads its own row, its own hooks and the router, never another source. The
solver imports the engine a run names when the run starts, and a mesher loads by name (`oceanmesh` only when `om2d`
builds). The daemon reads every tool at start-up. `tests/contracts/test_import_walls.py` pins each of these in a fresh
interpreter, with a time ceiling on `from trid3nt import case` and on making a model.

## Templates

A template is ONE yaml file under `trid3nt/templates/<engine>/`, named by the template, with the bare model
it is values over (`model`) and three parts. `values` is one flat map, name -> value: a literal, a `find`, a
`ref` to another value or an input of the engine (always marked, never a bare string), a `text` where a string
would otherwise read as a name, or a thing the engine's vocabulary names with its own values; any value may carry
a `reason`. There are no input, keyword, preset or composite categories: each is a value assigned to the model by
its name. `outputs` is kept apart - the reads and how each is published, with the `captions` and `sensitivity`
that describe them - and `search` is the text the docstring and the retrieval corpus read, never case.py. The
yaml holds values only; `assist/expansion.py` writes the same statements from every document (the one rule set),
and those statements are what registration loads, the lock pins and a generated `case.py` carries. The engine's
interface owns the inputs a template may assign and its `vocabulary` names where each thing and mesh recipe
imports from. A chain lists `find`, `fetch` (a source and request values) and optional `pipe` steps; each step names an engine-vocabulary operation and its values. A pipe reference to a prior intermediate chain uses that link as an operand; intermediate chains are local bindings. The contract is `contracts/trid3nt_contracts/template_file.py`.

    path = c.export_template("telemac_rain_on_grid")
    # Edit the exported file, then open it as this case's model.
    m = c.model(path, **values)

Copying writes the statements the registered entry expands to: a template that is a yaml file
(`trid3nt/templates/<engine>/<name>.yaml`) as its yaml expands, a bare model as the one statement that opens it. Edit the copy's
model assignments in Python, then load it
with `c.model`. The model holds the source it loaded. A declaration that fails
to load or build its workflow raises `TEMPLATE_INVALID`. Load Python from cases
you trust, as you would any Python module.

In case.py, state `m = c.model("river dye transport").pick(1)` to choose a
template by its catalog rank. Planning expands the direct declaration to a
named model call and records the rank in a comment. Subsequent runs read the
explicit name; `.pick` takes the template's name as well as its rank. A rank in `.fetch(k)` or `.find(query).pipe(k)` is rewritten the same way, and each of those verbs also takes the
name (`.fetch('<source>')`, `.find(query).pipe('<entry>')`); case.py never keeps a rank past a plan.

The rain-on-grid and water-table templates assign values on `c.model("telemac2d")` and `c.model("mf6_gwf")`.
The loader supplies `c` and `find` when it reads these files. In a case script, import `find`
from `trid3nt` to use the same expression. A `find(data_class=..., at=..., span_km=...)`
assignment states the input's fallback search. A supplied value on the same input takes
precedence over the search.

A link can state `region=m.inputs.extent` using another declaration of the same model.
The referenced declaration is resolved before the request and its bounding box is pinned
with that request. An engine may enlarge the region to satisfy its own coverage rule.

Assign an explicit polygon, layer or four-number box to `m.domain`. Boxes become closed polygons
in EPSG:4326. A separately consumed point such as `pour_point` still needs coordinates.

To extend a registered template, export it (`c.export_template(name)`) and edit the copy: a template is the statements
`m = c.model(<model>)` and its assignments, and a bare model or stage with no yaml of its own is the one statement that
opens it. A copy is loaded with `c.model(path, **values)`; there is no import of a registered declaration, since a
template has no module.
Loading a case workflow leaves the registered tools and search corpus intact.

The case holds each selected Python source under `data/<sha256>.py` and checks
its bytes on replay. A called template has one pin. A copy has its own upstream baseline from the last copy operation and its
own source hash. The lock's model row records both hashes and the called or
copied path. The run record carries `template_path`, `template_sha256` and
`template_upstream_sha256`. A moved case can load its held source after upstream
changes. A missing pinned declaration refuses with `TEMPLATE_SOURCE_MISSING`.

When upstream changes, fill reports `TEMPLATE_DRIFT` with the name, pinned and
current SHA-256 hashes in pinned_sha256 and current_sha256,
and a structured fix with call, args and diff. A called or extended model's fix
is `c.repin_template(name)`. A copied model's fix gives the case-relative path
to diff and the call `c.export_template(name)`. A copy with local edits raises `TEMPLATE_COPY_EDITED` unless the call supplies
`overwrite=True`. Make a new model after either operation to use the new
source. With strict off, the fill uses its pinned declaration. With strict on,
the same code refuses before the deck is staged.

## No pick

The fill picks nothing (`fill.py::register_rank_pick`). An input the model leaves unstated and the match could
fill refuses `DATA_SOURCE_UNSTATED`, its verdict's remedies the ranked candidates by fetcher name, and nothing
is fetched. A source the model names (`{"source": name}`) is called; one that held nothing refuses the same way,
naming the rest. The harness registers the walk at import - an unstated input takes the top survivor, and the
next where that held nothing - so a chat run picks as it always has.

## Aquifer input forms

MODFLOW uses one input each for saturated `thickness`, water-table elevation and
`conductivity`. `ThicknessBelowSurface(value)`, `DepthBelowSurface(value)` and
`Transmissivity(value)` state their alternative measures explicitly; each can wrap a
number, raster, or a `find`/fetch link. `layered_conductivity(layers, surfaces)` keeps
the K frames and bounding elevations as one value. The engine samples these inputs on
its model grid before converting. JSON callers can state the alternatives as objects with
the single keys `thickness_below_surface`, `depth_below_surface` or `transmissivity`.

## Generating a case script

`run()` resolves the recipe's data declarations and writes the editable `case.py`.
Selected operations state their settings as literal arguments. The recipe supplies its model
constructor, initial assignments and declared source searches. A called
declaration that precedes assignment-style recipes supplies its defaults through
the constructor. Only direct assignments and link arguments are editable by the
run. A named branch and ordinary Python statements keep their source spans.

A direct `...` is a refusal: the run leaves the partial file and refuses `CASE_VALUE_REQUIRED` with the location in
`case.py`, the expected value and the blocked inputs; the value is stated in `case.py`. An ellipsis inside a
payload or computed expression is outside the editable spans.

The generated `case.py` uses jupytext percent cells and runs as
`python case.py`. Its paths are anchored at the script, and its main guard calls
`m.run()`. The lock pins the input bytes. When rendering changes the model
identity, the SDK compares a standalone plan of the emitted bytes to the
checked deck before writing the script. Generated assignments qualify carrier keywords
that are also spelled by coupled bodies. A failed standalone check carries the verifier's stderr in its refusal.

## Scripts from chat

A chat case has one ordinary editable model. A different model returns a typed
conflict directing the caller to a new case. Native studies keep their own
study scripts and the finished model they read.

The chat `run` tool calls `run(plan=True)` on the open case's case.py (the same plan `pick` returns). The run gate (`docs/design/gates.md`) is asked once over the
planned case; a value is changed in `case.py` and planned again, never on the gate. At approval the script bytes,
lock, input graph and staged deck must still agree with what the gate was asked about. A change triggers a new plan
and a new ask.

The runner calls `m.run()` by executing a snapshot of the approved script bytes
in a fresh interpreter and process group. The handoff binds the script digest, the model
version of those declarations, the lock and input graph identity, and the
staged deck digest. A script publication or execution refusal reaches the
chat turn. The child's checked run records `CODEGEN_CHECKED`. `run` returns the run id as soon as the run starts and
`wait(run_id)` blocks until it ends (a stop of the wait stops the run); a chat run writes no runner lease, so it is not
re-attachable after a daemon restart. An edit of case.py made outside the daemon is planned again by the daemon's
case watch (`trid3nt_server/server/session/case_watch.py`).

`LOCAL_CORES` bounds affinity and numeric library threads. A positive
`time_limit` caps wall time; `SOLVE_BUDGET_S` bounds the mesh estimate. The daemon relays substeps, solve progress and
recorded outputs. Stop cancels the child's solver wait and records the
available partial products. Chat binds its case folder as the object store of the turn: fetched objects land in
`cache/`, input views under `data/views/`, and the run's products under `runs/<run_id>/`.

The editable pair lives in the case folder, `<case root>/<case title>/`. A chat run snapshots exactly as an SDK run
does: every fetch the turn makes is read through the case's lock and pinned under the case's `data/` (a chain's
retained files follow `RETENTION`), and each outside input a case names is copied there. Each approved run
keeps its own pair under `runs/<run_id>/` in the case, with every file the lock pins hard-linked beside it, so the
run folder is a case of its own: the lock is the record, and `case(<run folder>)` replays it with no store and no
pack step. The deployment runner uses the validated staged handoff.

For a point-seeded domain the script keeps the point and records the resolved
river or waterbody type as `place_type`. Handed banks use the `banks` input.

In QGIS, right-click an output layer and choose **Download run script** to
copy the pair into a new directory named for the run.

## Remote execution

A daemon with `TRID3NT_REMOTE_RUNNER_URL` submits reviewed chat runs to that
runner. With the URL unset the daemon uses its local child. An explicit remote
submission that cannot run returns a typed refusal. Standalone Python
starts its own runner on this machine.

The submitting daemon builds the bundle from the run folder (its script, lock and every file the lock pins) and links
that copy into the shared store (the `TRID3NT_RUNS_BUCKET` bucket, the one object store left) at relative case paths. The run instruction carries its served URI and
SHA-256 pins. The paired daemon verifies marked files and input objects before
using them. Unpinned reads refuse and a changed file returns
`DIGEST_MISMATCH`. The runner starts the same reviewed child and uses its own
core and solve time budgets.

The daemon WebSocket carries the run instruction, progress, correlated review
requests and replies, Stop, and the final record using the reviewed run's JSON
messages. The private child channel keeps its typed local handoff. The
submitting daemon shows gates and publishes outputs from the returned record.
The record's `runner` field holds the runner hostname. Completed calibration
files travel through the same shared store and remain available to the case.

See [Remote runner deployment](settings.md#remote-runner-deployment) for
endpoint and credential configuration.

## Calibration stages

Put a named study in `calibrate.py`. Its base is a finished model version from
the case. A packed case holds the base deck, mesh, and declared inputs for
replay from Python without a daemon or object store.

```python
from trid3nt import case

c = case("groundwater")
base = c.version(version).model
s = c.study(base, name="cal-1", observations=targets, parameters=bounds,
            stages=["screen", "calibrate", "resolve"], keywords={"noptmax": iterations})
s.screen()
s.calibrate()
s.resolve()
```

Use the same choice names and defaults as `calibrate`. `observations` names
the targets for the base engine and accepts the same declarations as `observe`
or `gauges`. Run the stated stages in order. Standalone screening uses `tune`
when stated and otherwise keeps the declared parameter set.

The last stage writes `studies/cal-1/`. The case lock pins every file with
SHA-256. `study.json` records the base version, stated choices, completed stages,
and available results, including tuned values, priors, posterior, phi and
residuals. The directory holds PEST++ output files and, when requested, the
resolved deck. The name is immutable. `STUDY_EXISTS` names the next free name.

Apply a completed study in `case.py` with `m.apply(c.study("cal-1"))`. It sets
the calibrated model values with origin `study`, and later assignments override
them. Applying to a different version adds a `STUDY_STALE` Form warning with
the study name and both version hashes. Strict fill refuses with that code.
Applying to the original version without further edits uses the exact pinned
resolve deck and solves it through the same engine.

Chat also keeps a separately downloadable `calibrate.py` with a lock and the
base version pin. The reviewed child runs its stages. When a review needs
a person's answer, the child sends a JSON gate request and the daemon shows the gate and returns the answer
(`study_run_gate`). This uses the same AUTO setting as the rest of the chat run.

Configure `c.model('calibrate', ...)` with its normal inputs and PEST++ dictionary keywords. Set
`m.stages = ["calibrate"]` to fit without re-solving the physical model. `m.run()` returns a
`StudyResult` in `Result.value`, with the study ID and completed stage IDs. A run with
`resolve` still returns the calibrated model's layer.

For explicit control from async Python, open the same configured model and call individual stages.

```python
from trid3nt.workspace.study import calibrate, open_study, screen

async with open_study(m) as study:
    ranking_run = await screen(study)
    fitted_run = await calibrate(study)
    result = (await study.result()).value
```

Call `resolve(study)` after `calibrate(study)` to publish the calibrated model. Stage functions return
their run IDs, and the open study holds its working files until the context closes. Use
`m.parameter_data` for native per-parameter columns and `m.parameters[...]["pilot_points"]` when building
the parameter mapping for pyEMU options. See [PEST++](pestpp.md#calibrate).

## The stance

A model is held `unattended` (`trid3nt/inputs/review.py`): the run gate proceeds (calling `m.run()` is the yes), nothing
is shown, a choice from a list refuses naming its options, no run refuses `NO_SESSION`, and the person's AUTO setting is never read. What no source states still
refuses where it is read (law 9): a river reach nobody states refuses `REACH_LENGTH_UNSTATED` as AUTO does.

## QGIS Processing links

`.pipe("native:slope", Z_FACTOR=...)` runs a QGIS Processing algorithm: the string is the algorithm's Processing id,
its parameters are keywords, and a second layer it takes (`OVERLAY`) is a link. `.find(query).pipe(k)` (or `.pipe('<name>')`) expands to the k-th (or the named) of the
routines and algorithms that take the link's value and, at a slot, give what the slot declares, listed in the
query rank order; `link.help()` lists compatible operations without a text query.
Every algorithm of the machine's Processing registry (all providers) is an inventory node: its layer parameters are
input ports, its layer output the output port, and `trid3nt/assist/inventory_rows.yaml` states the meaning an output
carries where QGIS's own help states it (slope is in degrees) or that it keeps its input's meaning (clip).
The step runs in a separate process on the system Python that carries PyQGIS (`trid3nt/qgis_headless/`), with no
canvas and no project, whether or not the plugin is connected; the graph pins the algorithm's provider version, its
arguments and its upstream digests, and a provider that changed refuses `QGIS_PROVIDER_CHANGED`. Processing receives
staged files from the graph, independent of canvas aliases. An algorithm that reads the open project, and every
algorithm on a machine without PyQGIS, is listed as unavailable with its reason and refuses to run in a case.
`trid3nt/qgis_headless/registry.json` is the registry as read on the build machine; `refresh_registry()` reads the
machine's own into `$TRID3NT_HOME/qgis/registry.json`, which then replaces it.

`run_qgis_algorithm` is the session tool for an algorithm over a layer already on the open canvas.

## Scientific values at input boundaries

A pipe receives a GeoDataFrame, a georeferenced rioxarray DataArray, or a
pandas Series indexed by time, as appropriate to the input. GeoDataFrame and
geo-interface inputs retain their feature properties; projected geometry is
converted to longitude/latitude at geometry slots. Extents also accept a
georeferenced raster or raster path. Bed accepts a DataArray on its declared
vertical frame; select one raster time or band before supplying it. Observation
and rain accept timestamped Series with their units stated in `attrs`; the
existing temporal gap and selected-time checks apply. Scalar, mesh and run
values do not acquire an implicit pipe representation.

Weather and wave inputs accept a mapping from quantity names to timestamped
Series, each with its units in `attrs`. Their stated station and reference time
must agree. Cloud also accepts a single Series. Single-series parquet files use
the same ingestion. Stated scientific values are content-pinned with their
metadata so a finished version can reconstruct its inputs.

## Case-scope links

`find(query, *, place=None, window=None)` takes a data class or free words. A link a case.py assigns to a plain
variable and no slot consumes resolves without a model: `link.resolve()` inside `with case.bound():` (or in its
own case.py) returns the value, and `m.run()` resolves every such link of the script before the fill. Each
resolves at its own `place` and `window`, else the case's area, and its rows are pinned under `scratch` in the
lock's link table, so a replay reads the pin. A link states its scope, never its destination: assigned to a slot
(`m.bed = link`), it is read at the model's place and time unless it states its own.

    terrain = find("terrain near Port Huron in June 2024").fetch(1)   # resolves at that place and window
    m.bed = terrain                                                   # written by the SDK where the class fits one free slot

An unbound resolve refuses `CASE_UNBOUND`. Words state a class, place or window only where unambiguous, else `...`
(`CASE_VALUE_REQUIRED` at the line). A place name is geocoded once and pinned. `Source.model` and `Model.run`
read the case-scope links off the script's namespace; the fill is the only caller that evaluates them.

## Coverage and strictness

```python
from trid3nt import find
from trid3nt.routines.interpolate_surface import interpolate_surface

bed = find("bathymetry").fetch(1)
m.bed = bed
form = m.run(plan=True).form
shortfall = form.coverage["bed"].shortfall
```

A bed that fits offers no coverage repair. A linked bed with unmeasured wet cells reports
`BED_WET_HOLE`, counts, shares and the farthest distance to a measured cell. Its scope
identifies the graph output, the wet polygon and the run's vertical frame. The gate
offers eligible repairs for that scope as a list and writes the chosen operation into `case.py` before
planning again. The SDK form exposes the same proposals in `shortfall.repairs`.

- `grid_soundings` takes measured survey points and preserves their datum and quantity.
  Its output is a sparse raster, with cell means at the survey's measured spacing.
- `to_elevation` converts a depth-below-datum raster to elevations on the same named datum.
  The bed slot refuses such depths until this move is explicit in the source.
- `to_datum` moves a raster onto a named datum using its published offset or an official
  offset at the measured footprint. Its result states the datum, quantity and provenance.
  A model link can name the run's frame with `target="run"`.
- `merge_surfaces` keeps the first surface's measurements, takes a second source through
  `other=...`, and records their provenance. The run's cut is passed as `region`.
- `interpolate_surface` paints holes inside `region` with an explicit `algorithm` and
  `max_distance` in pixels. The selection pass states approved settings as literals.
  A later settings change leaves those literals in place.
- `acknowledge_coverage` passes the input through and applies to one shortfall code on
  one observed input revision. A changed surface, frame or wet cut needs a fresh review.

Strict mode refuses unresolved wet holes. Without strict mode the plan carries the shortfall
as a warning. A mesh node without an elevation still refuses with `MESH_BED_UNPAINTED`.

`condition_dem` fills pits, depressions and flats. `delineate_watershed(dem, at=...)`
uses the DEM cell containing the EPSG:4326 point. A miss names the nearest viable cell
and a basin touching the DEM edge refuses as truncated.

A catchment is traced, never fetched: the template states `find(terrain, at=pour_point).fetch("usgs.three_dep.one_3_arcsec")
.pipe(condition_dem).pipe(delineate_watershed, at=ref("pour_point"))` as its domain. A link argument is a value;
`ref(name)` names a model input and is read off the run where the link runs, so the lock holds the point it read.

## Out of scope here

Generation for copies and extensions, fitting a domain to measured water, channel-aligned
interpolation, and sending a packed case in a runner request remain outside this surface.


## Management optimization

Call `c.model('optimize', files=..., model=..., decisions=..., objective=..., constraints=..., iterations=...)`
to fill and run a deterministic MODFLOW 6 management study. The files map native deck names to case
inputs. The [PEST++ design page](pestpp.md#optimize) describes the decision and forecast declarations.
`run(plan=True)` stages the deck for review. `run().value` returns an `OptimizeResult` with the objective trace,
decisions, and signed constraint margins. The reviewed chat run archives `optimize.py` and its lock.
The script can fill and run from its case directory on a machine with the solver images installed.

Use `from trid3nt.engines.pestpp.optimization import resolve_optimum` and
`resolve_optimum(c, result)` to apply a feasible result. This creates a separate native MODFLOW run
and returns its run ID, objective value, and measured constraint margins.


## Management trade-off

Call `c.model('tradeoff', files=..., model=..., decisions=..., objectives=..., constraints=..., generations=...,
population=..., generator=..., seed=...)` to fill and run a deterministic MODFLOW 6 trade-off study.
Constraints are optional. The files map native deck names to case inputs. The
[PEST++ design page](pestpp.md#tradeoff) describes the objective senses and the archive reader.
`run(plan=True)` stages the deck for review. `run().value` returns a `TradeoffResult` whose `candidates` are the
feasible non-dominated set; each holds its decisions, objective values, feasibility, Pareto front and
constraint slack. An empty feasible set is the `empty` outcome. The run paints the trade-off and its
constraint slack and publishes no raster or mesh, so no candidate becomes the answer by itself. The
reviewed chat run archives `tradeoff.py` and its lock.

Use `from trid3nt.engines.pestpp.tradeoff import resolve_candidate` and
`resolve_candidate(c, result, "r7")` to solve the pinned deck with exactly that candidate's decisions.
The separate native MODFLOW run returns its run ID and the objectives and margins measured again, and
names the candidate and the trade-off run it came from.


## Sequential data assimilation

Call `c.model('assimilate', files=..., model=..., cycles=..., parameters=..., observations=..., options=...)`
to fill and run a sequential PEST++-DA study over a pinned MODFLOW 6 deck. `cycles` are ordered
non-overlapping windows (zero-based id, one-based stress period); `parameters` carry their templates,
bounds and source, with `state: true` on a fixed initial-head parameter; `observations` carry their
instructions, per-cycle `values` and `weights`, and an optional `state_par_link`. The
[PEST++ design page](pestpp.md#assimilate) describes the cycle tables and the state linkage.
`run(plan=True)` stages the study for review. `run().value` returns an `AssimilateResult` with each cycle's
forecast and analysis phi and ensembles, the parameter evolution, the phi trace and the state
transfer. The reviewed chat run archives `assimilate.py` and its lock.

## Pelicun damage and loss

Use a completed `openquake_scenario_shaking` run in the same case. Read the
NSI inventory with `from trid3nt.engines.pelicun.assessment import inventory`
and `inventory(c, bbox)`. Select buildings by their string `fd_id`. Each entry
in `classifications` gives the Hazus `StructureType`, `DesignLevel` and, where
required, `HeightClass`. NSI material and neighborhood vintage alone do not
establish these properties.

```python
from trid3nt.assist.codegen import assessment_script

assessment_script(c, run_id=run_id, bbox=bbox, classifications=classifications)
```

Run `python assessment.py` beside `case.py`. The script reads the named
run's published PGA points, fetches or replays the pinned NSI window and
writes a separate [Pelicun assessment](pelicun.md) record with building points
and a chart of total expected repair cost. It never launches the upstream run.
A missing or incomplete scenario or missing PGA product refuses with
`PELICUN_UPSTREAM_REQUIRED`.

## The session code path

- The session is the one code path: the daemon holds no interpreter or container for model-written code, and the modules that carry a session request spawn no process.
- Consequential session code is user-gated: the tool body refuses an unconfirmed call, the confirmation is the server's to grant, and a model-supplied approval flag is stripped before the gate.
- A session request resolves as the session's answer, a typed refusal when no session is live (before anything is sent), a typed refusal when the window passes (pending entry dropped), or the session's own error raised as the tool's error. A reply from a session that is not the owner is refused.
- A borrowed provider layer opened in mode open is map context only: one journal line, no store entry, no packet row. An input row is materialised through the session and lands under its row-shaped cache key.
- An operation never fetches: it refuses naming the fetch verb when the layer was not given, and never reaches the registry, the cache read-through or a fetch module.
- The keyword read answers out of the module's own dictionary (keyword, help, choices, default, level, whether it names a file); the keyword surface is reached, never carried in a docstring.
- The tool library lists every registered tool once under one subsystem (unknown prefixes list as other) and every row under the class and kind it declares.

## Entry help and discovery

The SDK exposes `trid3nt.help(entry)`. Qualify a name with `template:`,
`source:`, `routine:` or `qgis:` where catalogs overlap. Every kind
reads its ports from the inventory node. Template help reads declared inputs and the slots' ports (`ports`). Source help
reads parameters, the output port, coverage and the publisher's `stac_id`. Routine and QGIS help
read the node's ports (`operation`: the primary input, the secondary inputs by name, the output, whether the output
keeps the input's meaning); a QGIS entry also states whether it can run here and why not. Use
`help("module:telemac2d", keyword="FRICTION COEFFICIENT")` for a module or
`help("settings")` for run settings. A source is named for its publisher: the dotted path
`publisher.dataset[.layer]` of its folder under `trid3nt/sources/`, every segment a valid identifier, and the row states
the publisher's own id verbatim as `stac_id` (`usgs/3dep/1-3-arcsec` is `usgs.three_dep.one_3_arcsec`; per segment
lowercase, each run of non-alphanumerics one `_`, a leading digit spelled out). A prefix is a node read off the rows:
`help("source:usgs")` lists the sources and prefixes beneath it and `help("source:")` the publishers. A URL, DOI or
ScienceBase id is a field of the row, never its name, and a version is in a name only where the publisher's id carries
one. A row is drafted from a STAC collection offline with `scripts/stac_draft_record.py` (publisher id required): what the
collection states is filled verbatim, every other field is an `{open_hole: need}`, and a row holding one refuses to load,
naming the hole. `m.help()` reads values and origins on a
particular model.

`link.help()` lists the operations that take the output declared for the link, read from the connections layer
(`trid3nt/assist/connections.py`). Pass a destination port to keep those that give it. Help reads declarations
without running links.

## Inventory and connections

Every function with an input or an output is a `Node` (`trid3nt/assist/inventory.py`), read from what its library
states: a routine's `typing.Annotated` signature, a source's record, a template's slots, a Python function's type
hints, a QGIS algorithm's registry row. A port is a form (raster, vector with a geometry, table, number) and a meaning,
a name of one vocabulary (the data classes and quantities our rows state) whose parents live in
`trid3nt/assist/ports.py` (terrain, bathymetry and channel survey are elevation). A routine states its ports on its
own parameters (`dem: Annotated[Any, Raster, Terrain]`) and `PASSES` on its return where its output states the meaning
its input stated (a clip, a datum move); without it an output's meaning is unknown.

`connections.py` reveals edges: forms match, a meaning a consumer requires must be stated by the producer or a child
of it, unknown never satisfies a stated requirement, a consumer requiring none takes any value of the form. Chains
are walked backward from what a slot wants: for each node that gives it, the shortest chains of nodes that feed it,
never repeating a node or a port type. `candidates(Need(want, have))` returns them unordered; `rank` orders them.
The ranker (`trid3nt/assist/ranker.py`) adds and removes nothing and never re-decides compatibility. It reads one key,
left to right, and a later signal only separates what every earlier one leaves equal: available before unavailable;
the meaning a chain gives against the meaning wanted (the stated meaning, then a child of it, then a child of that);
shorter before longer; a source's stated facts read against the run (provenance, coverage of the box, station
distance, cell against the mesh, recency, frame - `runtime/match.py::fact_key`); the library's own help text, by how
many of the caller's words (the quantity a slot asks for) it states; the wanted meaning is no word here, every candidate
was admitted on it. A full tie keeps the order it came in. The fill ranks its survivors through it
(`ranked_choice`). `link.help()` uses this order for compatible operations; `.find(query).pipe(k)` uses the SDK text
search order over the compatible operations.



## Search

`search(kind, query, *, context=None, limit=8)` returns ranked rows for one of `source`, `templates`, `algorithms`,
`settings`, or `keywords`. Each row carries its rank `k`, `name`, `what`, readiness, needs and ranking reason.
Source context can state `class`, `place` and `window`. Keyword context states `module`. Algorithm context may state
`on` as a Link or Port; the connections layer excludes incompatible operations before ranking. The caller resolves a
case variable name to its Link. The dense embedding backend is optional; lexical retrieval remains available.
`help` describes a known entry or exact keyword; use `search` for words. Inside `with case.bound():` a search is
held by the case under `q<n>` and returns `Found`, a list that also carries `handle`, `kind`, `query` and `context`;
`pick(decisions)` (`assist/pick.py`) writes the decisions of a turn into that case's case.py and plans once (workflows.md,
"The pick batch").

A bare `c.mesh()` starts an om2d recipe with no operations or template values.
For om2d, `h0` sets shoreline and signed-distance sampling. Sizing
operations use their own minimums, and generation uses the sizing field's minimum.
The bathymetric-gradient operation filters the supplied DEM at its full extent;
generation uses OceanMesh's iteration default.
The default TELEMAC mesh grades the feature sizing field after sizing the rim,
so the transition from the constrained outline into the interior remains graded.
For a point source inside the domain, the default TELEMAC mesh includes its
stated coordinates in OceanMesh's `pfix` alongside the constrained rim. The
recipe records these interior longitude/latitude pairs in `build.pfix`, so
changing the source location changes the mesh key. A supplied mesh or explicit
mesh recipe keeps its own constraints. The accepted mesh must still pass the
nearest-node wetness and interior checks.
Its `.pipe(...)` calls declare the operations in the mesh program.
