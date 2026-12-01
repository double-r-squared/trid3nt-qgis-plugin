# The SDK front - a case and its models

`trid3nt.case(path)` and a `Model` over one template declaration, used from plain Python with no daemon, no
harness, no server and no object store; each run starts a small runner of its own. The code is `trid3nt/workspace/`; the fill and the run under it are the template
runtime's own (`docs/design/workflows.md`).

## The object

    from trid3nt import case
    c = case("dye-l1")                 # the directory dye-l1 under the current one, opened or created
    m = c.telemac_dye_release(release=(lon, lat), spill_duration_s=1800, DURATION=1800.0)
    m.FRICTION_COEFFICIENT = 35        # checked on set
    form = m.fill()                    # every input's verdict and the written, checked deck; nothing solved
    result = m.run()                   # a Result, or a Failure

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
  the line; the value held before stays. `None` unstates a value.
- Reading a name gives the value in force: the model's, else the template's, else the module dictionary's
  own. `repr(m)` lists each with its origin.
- The model version hashes its template pin, stated inputs, keywords, steps and strictness.

## From zero and existing engine files

For a bare model, state the native keywords and use `files={deck_name: source}` for native assets.
`c.model("telemac2d", steering="river.cas")` reads the steering through the engine dictionary and copies
its local input files into the case. `c.model("mf6_gwf", simulation="mfsim.nam")` loads the native
package graph through FloPy, retaining its grid and external files. The fill labels imported values
with origin `file`. In chat the same entries take staged object URIs. MODFLOW takes a ZIP with
`mfsim.nam` at its root, so package paths resolve together. `c.model("epanet", inp="net.inp", DURATION="48:00")`
solves a supplied EPANET network, its stated keywords overriding the file's keyword sections (`docs/design/epanet.md`).

To attach a TELEMAC body, supply `coupling=[{"module": "waqtel", "process": process}]` and state its
keywords on `m.waqtel`. Use `steering` on the body declaration to change its generated steering name,
which is `waqtel.cas` for WAQTEL. The module and any required process come from the caller.

## fill and run

- `m.fill()` is the template fill (`Workflow.filled`) over what the model states and, where it is ready, the
  engine's launch up to its deck (`Workflow.prepared`: the world, the mesh, the settle, the deck written and its
  staged directory checked against itself) -> a `Form`: each input's `Verdict` (state, value, origin, source, code,
  reason, remedies), `ready`, the `(code, sentence)` that keeps it from ready (an input's, or the typed refusal the
  launch stopped on), `deck` (a `Staged`: the run id, the sha256 of every file the engine receives by its name in
  the run directory, one sha256 over them all - the lock's deck hash - and the mesh's content key) and `checked`
  (the staged deck passed the engine's own check; a deck is staged only once it has, and where the check refused
  the refusal's code is `<ENGINE>_STAGED_*`). Nothing is solved. It never raises for an input; a fault in the code
  still raises.
- `m.run()` solves the deck the last fill wrote (`Workflow.execute(state, deck)`: the engine's `solve`, the
  publish, the record) under a runner of its own (The runner, below) with no emitter bound: the products are
  written to the case directory and recorded as a daemon run's are, and reach no map. It blocks and returns a
  `Result` (run id, the typed result as the run's log carries it, the run's journal record) or a `Failure` (code,
  sentence, and the form where the fill refused).
- STALENESS. A written deck is solved only while it is current: the model's `version` is the one the fill was made
  at, the model's row of the case's lock (what each input read, the template's version, the mesh key and the deck
  hash) is the one the fill left, and every staged file still hashes to the deck's sha256. No clock is read. A set
  that changes a value changes the version; another fill of the same template in the case rewrites the row. A deck
  that is not current is dropped, its staged copy removed, and the run fills again - mesh, settle and deck - before
  it solves. A deck is solved once. A model run again unchanged - the same version and deck sha256 - re-attaches to
  its run while that run is under way and returns it once it finished complete, printing `nothing changed since run
  <id>; change an input to re-solve`; there is no re-solve flag. PEST++ stages the first selected tool at fill. Later
  stages write their own decks when their inputs are known.
- The run's record names `template`, `case`, `model` (the template a model was made over) and `version`; a call
  through the daemon records its template and the turn's case, and no model or version. Each recorded output is
  the layer whole as a reader loads it, so a run read back off its record loads as the map would load it.

## The runner

An SDK run is always detached. `m.run()` fills in the caller's process, then hands the deck to a runner it starts in
a session of its own (`trid3nt/workspace/runner.py`: `start`, `serve`), and waits on the run's lease and log. The
runner is the chat's supervisor (`run_child`): it starts a child interpreter that solves the handed deck in the case
(`solve`), relays the child's events, bounds the run by `SOLVE_BUDGET_S` and stops it on a cancel. The handoff -
the case root, the template the model was made over, the deck pickled against it, the settings the run states with
the person's binding over them, `LOCAL_CORES`, `SOLVE_BUDGET_S`, `EPHEMERAL` and `EPHEMERAL_BEATS` - is held under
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
  engine stop itself and keep what it wrote, `force` kills it); the waiter's `m.run()` returns a `Failure` whose code
  is the reason. A run whose runner is gone has its container stopped by name - a killed `docker run` client leaves
  its container running. A run the case never started refuses `RUN_UNKNOWN`.
- BUDGET AND EPHEMERAL. A positive `SOLVE_BUDGET_S` stops the run gracefully once it passes, its reason
  `SCRIPT_TIME_BUDGET`. With `EPHEMERAL` on (off by default) the waiter beats the lease (`caller.beat`) and a run whose
  waiter misses `EPHEMERAL_BEATS` beats stops gracefully, its reason `ephemeral_lapsed`.
- A RUNNING LOOP. `fill()`, `run()` and a study's stages run their coroutine on a private loop in a worker thread with
  the caller's context copied when a loop is already running in the calling thread (a notebook cell); an interrupt
  cancels it there and is raised in the caller once it has ended.
- THE PERSON'S BINDING. What the person bound around `fill()` or `run()` (`bind_run`, e.g. `VERBOSE` 2) is held as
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
keyword, through `describe_keywords`. `c.help()` lists the registered templates and bare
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

- `case(path)` opens or creates the directory; a bare name is that directory under the current one. Its name is
  the `case` its records carry. The directory is the whole truth: a run needs no object store, and the case moves
  whole - every path it records is relative to it. Daemon cases (the document store) are not directories.
- THE FILESYSTEM BACKEND. `trid3nt/store/objects.py` `FileStore` is the object store over one directory: the
  calls every run makes (`put_object`, `get_object`, `head_object`, `list_objects_v2` and its paginator,
  `download_file`, `upload_file`, `delete_object(s)`), `s3://<bucket>/<key>` standing at `<case>/<bucket>/<key>`
  for the case's own buckets `data`, `runs`, `cache`, a missing object raising S3's own `ClientError`. A fill or
  run of a model binds it for its task (`bind_store`, a context variable): `client()` answers with it,
  `runs_bucket()` is `runs`, `cache_bucket()` is `cache`, `work_dir()` is `cache/work`, and the journal is
  `runs/run_journal.jsonl`. The binding crosses into the mesh build's child with the other bound variables, and
  the solve's supervisor thread runs in the launch's context. The daemon binds none and keeps its store.
- THE SOLVE. A local-docker solve already reaches the store only from this process: the launch reads the staged
  manifest and copies each staged input into the run directory, the container sees only that directory
  (`--network none`), and the supervisor writes the outputs and `completion.json` back through the store. So
  under a case the box reads `cache/` and writes `runs/<run_id>/`, and no worker changes.
- A read under `data/` checks the file's sha256 against its name on every read (`DIGEST_MISMATCH`).
- Each record names what it read and wrote by its path relative to the case (`runs/<run_id>/<file>`).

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
  holds several, refuses with the run ids as its remedies; the review card offers them to a person as before. A
  value the fill derives deterministically and a gate offers is still taken, labeled.

## What loads when

Each subsystem loads when it is used. `import trid3nt` and `from trid3nt import case` load the front and no engine; a
model over a template loads that template's engine and nothing of the others. The tool registry names every tool when
`trid3nt.tools` imports - the registration rows and the source rows on the sources tree - and imports a tool's module
when the tool is first read; one source loads its own row, its own hooks and the router, never another source. The
solver imports the engine a run names when the run starts, and a mesher loads by name (`oceanmesh` only when `om2d`
builds). The daemon reads every tool at start-up. `tests/contracts/test_import_walls.py` pins each of these in a fresh
interpreter, with a time ceiling on `from trid3nt import case` and on making a model.

## Templates

    c.copy_template("telemac_rain_on_grid")
    copied = c.model("templates/rain_on_grid.py", **values)
    called = c.telemac_rain_on_grid(**values)

Copying writes the registered declaration byte for byte. Edit the copy's
model assignments in Python, then load it
with `c.model`. The model holds the source it loaded. A declaration that fails
to load or build its workflow raises `TEMPLATE_INVALID`. Load Python from cases
you trust, as you would any Python module.

The rain-on-grid and water-table templates assign values on `c.telemac2d()` and `c.mf6_gwf()`.
The loader supplies `c` and `find` when it reads these files. In a case script, import `find`
from `trid3nt` to use the same expression. A `find(data_class=..., at=..., span_km=...)`
assignment states the input's fallback search. Its `.steps(...)` states the allowed coverage
steps. A supplied value on the same input takes precedence over the search.

Assign an explicit polygon, layer or four-number box to `m.domain`. Boxes become closed polygons
in EPSG:4326. A separately consumed point such as `pour_point` still needs coordinates.

To extend a registered Python declaration, write a module under the case's templates
directory and use `c.model("templates/extension.py", upstream="telemac_dye_release", **values)`.
A `from` import names the upstream declaration module and takes its members
from the case's pin. For example, an extension can import `INPUTS`,
`STEERING`, `OUTPUTS`, placement declarations and the upstream callable,
replace `CAPTIONS`, then call `register_workflow` with its own module and
chosen coercions. A new `STEERING` body extends the engine wrapper directly.
Loading a case workflow leaves the registered tools and search corpus intact.

The case holds each selected Python source under `data/<sha256>.py` and checks
its bytes on replay. A called template and its extensions share an upstream
pin. A copy has its own upstream baseline from the last copy operation and its
own source hash. The lock's model row records both hashes and the called or
copied path. The run record carries `template_path`, `template_sha256` and
`template_upstream_sha256`. A moved case can load its held source after upstream
changes. For a legacy lock whose recorded hash differs from the installed
source, the SDK refuses `TEMPLATE_SOURCE_MISSING` until that source is available
or the caller explicitly takes the installed version.

When upstream changes, fill reports `TEMPLATE_DRIFT` with the name, pinned and
current SHA-256 hashes in pinned_sha256 and current_sha256,
and a structured fix with call, args and diff. A called or extended model's fix
is `c.repin_template(name)`. A copied model's fix gives the case-relative path
to diff and the call `c.copy_template(name)`. A copy with local edits raises `TEMPLATE_COPY_EDITED` unless the call supplies
`overwrite=True`. Make a new model after either operation to use the new
source. With strict off, the fill uses its pinned declaration. With strict on,
the same code refuses before the deck is staged.

## No pick

The fill picks nothing (`fill.py::register_rank_pick`). An input the model leaves unstated and the match could
fill refuses `DATA_SOURCE_UNSTATED`, its verdict's remedies the ranked candidates by fetcher name, and nothing
is fetched. A source the model names (`{"source": name}`) is called; one that held nothing refuses the same way,
naming the rest. The harness registers the walk at import - an unstated input takes the top survivor, and the
next where that held nothing - so a chat run picks as it always has.

## Generating a case script

The entry point is `trid3nt.assist.codegen.generate(template, values, form, case_dir=...)`,
where `form` comes from a strict SDK fill with the harness loaded.
`Script` carries `text`, `path`, `checked`, and a typed `refusal`.
The generator supports called templates with a checked staged deck. Each
recorded input needs an SDK declaration. A runtime companion that has no
Model input returns the SDK's refusal before a script is published.

A matched source is written as `m.<input> = {"source": name, **options}`.
The SDK checks explicit options with the registered row's validator at
assignment and applies them to the issued request. The slot supplies omitted
request arguments. A bare `{"source": name}` still uses the slot's full request.
`Form.choices` records the successful requests per input in order, including the
source, its rank among the eligible rows the matcher exposed, candidate count,
and the request options. An ordered bed walk becomes a list of source
declarations. The domain, where the template declares one, is written as the
first input whenever the run states it, chose its source or reviewed a polygon
or layer; a point-seeded domain is left to its template find line, and a
domainless native entry gets no domain. `Form.steps` carries the coverage
overrides the run stated and `Form.interpolation` the interpolation each input's
effective steps resolved to at the fill. The generator renders the effective
steps - the run's overrides, else the template's defaults - expanding
`interpolate_surface` with both its arguments: an explicit caller value as
written, an untaken one the value the fill resolved, commented with the setting
it came from. A later setting change therefore cannot alter the replayed deck.
Other steps are written bare.

The generator checks assignments through a fresh Model. It then runs the
candidate file's fill in a fresh interpreter with the harness and server
unavailable and compares its staged deck hash to the reviewed deck. A typed
refusal or deck mismatch leaves no new script. An existing different script
is preserved.

The generated `case.py` uses jupytext percent cells, imports `trid3nt`, and
runs with `python case.py` from its case directory. The main guard keeps
the fill and solve out of the forkserver child. Each run reads the case's
pinned data.

## Scripts from chat

When the final review proceeds, the daemon captures its accepted edits and
source requests. Once the workflow stages its deck, and before it solves, the
daemon checks the generated declarations through the SDK, then starts the saved
script in a fresh interpreter and process group. The child loads the pinned
template and receives the reviewed launch state over a private inherited
channel. Its fill checks the model version, lock row, and staged file hashes
against the reviewed deck. The child solves that deck and records
`CODEGEN_CHECKED` with `checked=True`. A changed handoff refuses by name.

`LOCAL_CORES` bounds the script process's affinity and numeric library
threads. A positive `SOLVE_BUDGET_S` caps its wall time. The daemon forwards
the existing substeps and solve-progress messages and publishes the child's
recorded outputs through the existing layer registry. Stop cancels the
child's solver wait, which stops the container and records the same partial
products. With local execution, a generator refusal is recorded and the run solves in-process. The supervisor is
the SDK runner's (`run_child`, The runner); the daemon calls it in its own process and relays its events to the
emitter. A chat turn binds its case folder as where a fetched input's image lands (`data/views/<name>.png`).

The first pair is kept at `$TRID3NT_HOME/cases/<case_id>/case.py` and
`trid3nt.lock`, with a lock snapshot under `versions/`. Every generated pair
is also kept under `runs/<run_id>/` in the case and at the same run prefix in
the runs bucket. Later runs preserve the case's editable pair. The lock pins
the bytes served to the original run. Running the script calls `c.pack()` to
download and verify those pins before filling and solving locally. The
daemon's child uses its verified, staged handoff and the deployment store.

For a point-seeded domain the script keeps the original point and declares the
resolved river or waterbody type with its existing `place_type` field. Handed
banks are pinned through the existing `banks` input.

In QGIS, right-click an output layer and choose **Download run script** to
copy the pair into a new directory named for the run. The action uses the
existing signed object download.

## Remote execution

A daemon with `TRID3NT_REMOTE_RUNNER_URL` submits reviewed chat runs to that
runner. With the URL unset the daemon uses its local child. An explicit remote
submission that cannot run returns a typed refusal. Standalone Python
starts its own runner on this machine.

The submitting daemon links a copy of the reviewed case into the shared store
at relative case paths. The run instruction carries its served URI and
SHA-256 pins. The paired daemon verifies marked files and input objects before
using them. Unpinned reads refuse and a changed file returns
`DIGEST_MISMATCH`. The runner starts the same reviewed child and uses its own
core and solve time budgets.

The daemon WebSocket carries the run instruction, progress, correlated review
requests and replies, Stop, and the final record using the reviewed run's JSON
messages. The private child channel keeps its typed local handoff. The
submitting daemon renders cards and publishes outputs from the returned record.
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
results from an earlier stage, the child sends a JSON request and the daemon
renders the existing card and returns the decision. This uses the same review
mode as the rest of the chat run.

Configure `c.calibrate(...)` with its normal inputs and PEST++ dictionary keywords. Set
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

A model is held `unattended` (`trid3nt/inputs/review.py`): every gate proceeds with its inputs labeled, nothing
is drawn, no run refuses `NO_SESSION`, and the person's AUTO setting is never read. What no source states still
refuses where it is read (law 9): a river reach nobody states refuses `REACH_LENGTH_UNSTATED` as AUTO does.

## Coverage and strictness

    m.steps = {"bed": ["merge_surfaces", ("interpolate_surface", {"max_distance": 50})]}
    form = m.fill()
    form.coverage["bed"]        # Coverage: text, shares by source, unmeasured share, steps, shortfall
    form.warnings               # each unresolved Shortfall the fill let run (strict off)
    c = case("dye", strict=True); m.strict = False   # the model's own wins over its case's

- A COVERAGE STEP is declared, never implicit: a name and its arguments (`trid3nt/inputs/coverage.py` `Step`),
  the name being the derive that runs it - `merge_surfaces` (the bed walks the next ranked surface while the water
  is left a wet hole; with no rank walk registered the walk ends at the sources the model named),
  `interpolate_surface` (the holes inside the cut filled by `algorithm` up to `max_distance` pixels, each unstated
  argument the setting in force, `FILL_ALGORITHM` / `FILL_MAX_DISTANCE`) - or `accept` naming a shortfall's code.
  A slot states the steps it runs (`Slot.steps`; the bed's are those three); any other refuses at the set.
- THE TEMPLATE STATES ITS DEFAULT STEPS on its row (`Input(BED).find("bathymetry").steps("merge_surfaces",
  "interpolate_surface")`), so a bare template call and every daemon run lay the bed as before (a TELEMAC deck
  filled from a raster bed is byte-identical to the one before the steps were declared). The engine and the
  framework state none. A GeoClaw bed, an engine laying its own ladder, states `interpolate_surface`, which
  interpolates a layer of soundings and never a raster the engine lays whole. `m.steps = {input: [...]}` states a
  model's own over its template's, `()` none at all; the steps are part of the model's version.
- THE OPERATIONS ARE FUNCTIONS. `merge_surfaces(layers, region=None, name=None)` and
  `interpolate_surface(layer, region=None, algorithm=None, max_distance=None, name=None)` are registered derive
  tools (`trid3nt/routines/`), callable from a script inside `c.bound()` as from chat: each returns a two-band
  raster whose band 2 names each cell's source (`FILLED` for an interpolated cell), with the share each source
  reached and the share nothing reached. The bed slot lays its surfaces through the same code.
- COVERAGE AS DATA. Each input whose ingestion measures its coverage reports a `Coverage` on the form: the
  coverage lines the ingestion already says (on the card and the journal), the share each source valued over the
  water (the grid where the domain was cut with no polygon), the share nothing valued, the steps in force, and the
  `Shortfall` its declared steps left: `code` (`BED_WET_HOLE`), `cells`, `share`, `farthest_px` (from the
  farthest unvalued cell to a valued one) and `remedies`, each a `Step` - a `merge_surfaces` per ranked source
  the bed has not laid (by `source`), the `interpolate_surface` that reaches `farthest_px` where none declared
  reaches it, and the `accept` naming the code. No sentence is composed for a remedy.
- STRICT. A shortfall is RESOLVED when the steps declared answer it (nothing is left short) or an `accept` names
  its code. `strict=False` (the SDK's default): an unresolved shortfall is a warning on the form and the run goes
  ahead where the engine can. `strict=True` (the harness registers it at import, so every daemon run): it refuses
  `BED_WET_HOLE` as before, the shortfall and its remedies on the form. A node the engine would carry no value at is
  not a strictness level: the mesh refuses `MESH_BED_UNPAINTED` under both. The record names `strict`.

## Out of scope here

Generation for copies and extensions, fitting a domain to measured water, channel-aligned
interpolation, and sending a packed case in a runner request remain outside this surface.


## Management optimization

Call `c.optimize(files=..., model=..., decisions=..., objective=..., constraints=..., iterations=...)`
to fill and run a deterministic MODFLOW 6 management study. The files map native deck names to case
inputs. The [PEST++ design page](pestpp.md#optimize) describes the decision and forecast declarations.
`fill()` stages the deck for review. `run().value` returns an `OptimizeResult` with the objective trace,
decisions, and signed constraint margins. The reviewed chat run archives `optimize.py` and its lock.
The script can fill and run from its case directory on a machine with the solver images installed.

Use `from trid3nt.engines.pestpp.optimization import resolve_optimum` and
`resolve_optimum(c, result)` to apply a feasible result. This creates a separate native MODFLOW run
and returns its run ID, objective value, and measured constraint margins.


## Management trade-off

Call `c.tradeoff(files=..., model=..., decisions=..., objectives=..., constraints=..., generations=...,
population=..., generator=..., seed=...)` to fill and run a deterministic MODFLOW 6 trade-off study.
Constraints are optional. The files map native deck names to case inputs. The
[PEST++ design page](pestpp.md#tradeoff) describes the objective senses and the archive reader.
`fill()` stages the deck for review. `run().value` returns a `TradeoffResult` whose `candidates` are the
feasible non-dominated set; each holds its decisions, objective values, feasibility, Pareto front and
constraint slack. An empty feasible set is the `empty` outcome. The run paints the trade-off and its
constraint slack and publishes no raster or mesh, so no candidate becomes the answer by itself. The
reviewed chat run archives `tradeoff.py` and its lock.

Use `from trid3nt.engines.pestpp.tradeoff import resolve_candidate` and
`resolve_candidate(c, result, "r7")` to solve the pinned deck with exactly that candidate's decisions.
The separate native MODFLOW run returns its run ID and the objectives and margins measured again, and
names the candidate and the trade-off run it came from.


## Sequential data assimilation

Call `c.assimilate(files=..., model=..., cycles=..., parameters=..., observations=..., options=...)`
to fill and run a sequential PEST++-DA study over a pinned MODFLOW 6 deck. `cycles` are ordered
non-overlapping windows (zero-based id, one-based stress period); `parameters` carry their templates,
bounds and source, with `state: true` on a fixed initial-head parameter; `observations` carry their
instructions, per-cycle `values` and `weights`, and an optional `state_par_link`. The
[PEST++ design page](pestpp.md#assimilate) describes the cycle tables and the state linkage.
`fill()` stages the study for review. `run().value` returns an `AssimilateResult` with each cycle's
forecast and analysis phi and ensembles, the parameter evolution, the phi trace and the state
transfer. The reviewed chat run archives `assimilate.py` and its lock.

## The session code path

- The session is the one code path: the daemon holds no interpreter or container for model-written code, and the modules that carry a session request spawn no process.
- Consequential session code is user-gated: the tool body refuses an unconfirmed call, the confirmation is the server's to grant, and a model-supplied approval flag is stripped before the gate.
- A session request resolves as the session's answer, a typed refusal when no session is live (before anything is sent), a typed refusal when the window passes (pending entry dropped), or the session's own error raised as the tool's error. A reply from a session that is not the owner is refused.
- A borrowed provider layer opened in mode open is map context only: one journal line, no store entry, no packet row. An input row is materialised through the session and lands under its row-shaped cache key.
- An operation never fetches: it refuses naming the fetch tool when the layer was not given, and never reaches the registry, the cache read-through or a fetch module.
- The keyword read answers out of the module's own dictionary (keyword, help, choices, default, level, whether it names a file); the keyword surface is reached, never carried in a docstring.
- The tool library lists every registered tool once under one subsystem (unknown prefixes list as other) and every row under the class and kind it declares.
