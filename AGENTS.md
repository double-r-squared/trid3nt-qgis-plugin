# TRID3NT - agent charter

You are working in the TRID3NT repo: a QGIS plugin + local agent daemon
for AI-driven geospatial modeling - a framework whose extension points
(rows, contracts, seams) are how capability is added. Read this, then
docs/CONVENTIONS.md, then the docs/design/ page for any feature you
touch, BEFORE writing code. Inherit the structure; do not improvise.

## The map

- Three packages, imports one way: `trid3nt` imports neither other,
  `trid3nt_harness` imports `trid3nt` only, `trid3nt_server` imports
  both. `tests/contracts/test_package_imports.py` pins it, string module
  paths included. The SDK owns each seam an upper package fills - the
  emission hook (`render/emission.py`), the input review and draw
  (`inputs/review.py`), the Persistence handle - and the upper package
  registers at start-up; with nothing registered nothing is emitted and
  nothing asks.
- `trid3nt/` - the SDK, the domain, by subsystem:
  `engines/<engine>/` (each engine's module wrappers and dictionary,
  authoring, `engine.py`, `workflow.py`, `bare.py`), `templates/<engine>/`
  (the templates), `runtime/` (the fill, `fill.py`, its ranker,
  `match.py`, and the template machinery), `solver/` (the one executor,
  which knows no engine and loads an engine by name; `tool.py` its two
  tools), `sources/` (the fetchers, the router and the
  cache - the registry of sources, named from their declarations,
  `declared.py`, and loaded on first use), `mesh/` (the one mesh front and its
  meshers, which knows no engine), `routines/` (the derive functions
  over layers - merge, interpolate, the flowline edits), `probe.py` and
  `qgis.py` (the point probe and QGIS session operations), `tools/` (the
  lazy session tool registry and its declared readers).
  A tool is a declarative session action the model can invoke. A template,
  data source, routine or QGIS operation is an entry. Entries are searched
  in their own catalog, ranked and pruned against the choice point, then
  selected and expanded into case.py. Sources execute through their declared
  router rows. Routines take inputs and yield outputs. Tool registration
  and entry discovery have separate readers. `assist/`
  (`codegen.py` the case-script codegen, `policy.py` the fill policy -
  the rank pick and strictness - an upper package registers),
  `workspace/` (case, cases - the case folders, the only list of cases -
  model, lock, study: `from trid3nt import case`),
  `render/` (the FORMAT SET a product reaches the map in - a COG
  raster, a GeoJSON vector, an MDAL mesh with the dataset files beside
  it, a chart payload - the publish mechanism, the presets and the
  restyle seam), `inputs/` (the typed inputs and their ingestions,
  and the slots; it imports nothing from `engines/`, `templates/` or
  `solver/`),
  `credentials/` (the connect handshake and the key resolver),
  `settings/`, and
  `store/` (`objects.py` the object store's one client and the bucket
  names, `cases.py` the chat and session documents, `sweep.py` the cache sweep).
- `trid3nt_harness/` - the control plane: `model/` (`adapters/` the LLM
  providers - the ONLY place provider nouns appear - and the turn
  `guards/`), `inputs/gate/` (the input review, draw, confirm, cards
  and pending registries), `tools/` (`search/` tool retrieval and the
  search tools, the dispatch-seam kwargs cleanup, the routing corpus).
- `trid3nt_server/` - the daemon: `server/` (session/ turn/ dispatch/
  protocol/), `render/` (the one emission seam and the session's
  pipeline state), `main.py`.
- `workers/` - the telemac solver worker plus the mesh and qgis
  legs. Worker code is INERT until its image is
  rebuilt: absolute -f/context paths, provenance-check the new code is
  IN the image, smoke through the image - never through mounted source.
- `contracts/` - typed wire + registry contracts, with their own suite
  in `tests/contracts` (the `test-packages` slice) and their committed
  JSON Schema mirror in `contracts/schemas` (regenerated, never
  hand-edited).
- `plugin/` - the QGIS dock (installs as `trid3nt`). `tests/` - the
  offline suite, mirroring the product tree; the six slices are its
  directories, named by the `make test-*` targets law 1 lists.
  `scripts/` - the entry points you type, plus the dictionary
  extractors.
  `dev/` - the dev tools, which git does not carry and the remote never
  sees: `lint/` (the prose guards), `instruments/` (measure + render
  the generated pages), `packet/` (the delivery renderers), `drivers/`
  (the live drive lane), `testing/` (the live-run harness and the
  canaries), `staging/` and `local/`. `docs/` - the manual, the directory
  maps, the design pages and the generated template pages.
  The repo carries the SYSTEM; the reading material - rows, proposals,
  recipes, research and the three ledgers - sits in gitignored
  `docs/local/`, backed up and off the remote, and the rulings record -
  what was decided and why - is kept outside the repo entirely.

## The laws

1. Gates scale with the change. Every job runs `make test-changed`
   (the slices the paths changed since the job's starting HEAD reach
   through the import graph; foundation packages, test infrastructure,
   deletions and unknown paths select every slice; `test-packages`
   always runs), then `make lint`, each foreground, plus the canary of
   the piece that changed. The full suite, `make test` - the six slices
   `make test-fetchers`, `make test-spatial`, `make test-engines`,
   `make test-server`, `make test-model-surface`, `make test-packages`,
   one target per subsystem, each its own foreground invocation - runs
   when the queue is idle and before any showcase; a failure there is
   traced between the last green full run and now. Each slice expands to
   `env -u TRID3NT_CACHE_BUCKET venvs/agent/bin/python -m pytest <dirs>
   -p no:cacheprovider --timeout=300 -q`, paths unquoted. The six slices
   are six invocations by convention, not by force: the root
   `[tool.pytest.ini_options]` sets `--import-mode=importlib` and no
   test directory carries an `__init__.py`, so the whole suite collects
   and runs as one. Baseline is EXACTLY ZERO failures in every slice;
   the directory map and the live per-slice counts are `tests/README.md`.
   Anything else: investigate - a flake claim requires an isolation
   rerun as proof.
2. Run gates FOREGROUND and wait for each summary line. Never
   background a gate and exit - your run dies with your process, and
   unverified work is not done work.
3. The live stack runs on THIS box: MinIO :9000, the daemon via
   `make agent`, local docker solvers. `set -a; source .env.local;
   set +a` for env. Server changes end with daemon restart + the canary
   of the piece that changed, through the product path,
   `python -m dev.testing.canaries <name>`, which exits
   non-zero unless the run's own products were read AND its delivery
   packet assembled. A canary is a drift check, not a result: it runs
   once when a module or feature lands and again only when that piece
   changes, under 30 minutes end to end. A full-resolution run is a
   showcase, run only on NATE's request. `dev/instruments/ws_smoke.py`
   calls the LLM endpoint: run it once, and only for server, protocol
   or model changes. You run these yourself.
4. Behavior-preserving refactors move code verbatim; every reference
   site (tests, monkeypatch paths, source-inspection anchors,
   parents[N] depths) moves WITH it - grep the old path to zero, clear
   bytecode after tree moves.
5. Delete, don't disable. Deletions register in
   docs/local/DELETION_LEDGER.md with trace evidence. Before deleting or
   building around anything, verify the kickoff's load-bearing claims
   against the code and the ledger - kickoffs can carry stale
   premises, and a correct stop beats a wrong execution.
6. Non-trivial design decisions are NATE's: surface the fork with
   options and a recommendation; do not pick silently. If blocked or
   out of budget, stop CLEAN - tree revertible, report exact state -
   never half-wired.
7. Every new tool has one declaration and loader, a co-located intent
   corpus where it is searchable, a declaration and dispatch test, and a
   retrieval top-8 check in its tool surface. Every new entry has one
   owning declaration and loader, co-located discovery text, and a
   catalog-surfacing pin. A template pins the template set and proves
   expansion. A data source declares its request and actual output and
   coverage. A routine or QGIS algorithm declares required input and
   output kinds and proves compatibility, exclusion, expansion and
   replay through the run path. Search tests assert rank within the
   declared choice scope. Entries never leak into tool schemas on a cold
   index, a pin, a prior call or a later search turn.
8. Emission belongs to the framework, not the workflow. Workflows hold
   orchestration and judgment; plumbing belongs to the framework.
   Inputs surface via the emit-on-fetch seam (`purpose=` on router
   fetches); results reach the map through `render`'s format set, and
   what a run published is written onto its own journal record as it is
   emitted - one registry, never two. Cadence is the module's own
   printout-period KEYWORD, stated by each deck as its opinion and
   overridden by the user under that name, and failure retracts
   nothing. Gates are DECLARED (GateSpec metadata + pure estimate/pin
   providers owned by the engine). Hand-wired emission or gating in a
   composer is a defect.

9. NEVER INVENT THE WORLD. No demo/synthetic physics baked into
   product code - a physics-consequential value with no real data
   source REFUSES (typed error naming the need); it never defaults.
   Proofs and demos run on real ingested data; if you cannot make the
   real thing work, STOP and say so LOUDLY - never hand over synthetic
   results for spot-checking as if they were the product. Synthetic is
   for isolated verification gates only, banner-labeled, never the
   deliverable.

## Opinions

`docs/OPINIONS.md` holds the system's stances: defaults, what is assumed about each input, which step owns what.
Read it before changing behaviour. A change that contradicts an opinion is NATE's call; surface it, do not decide it.

## How to write code here

- EVERY KIND OF CODE HAS ONE HOME. The engine's module is the unit: a
  template is values over one module - keywords, DATA rows, placed
  reads, an answer, captions for those - and nothing below the
  template layer names a template or a question. A template package
  holds its template module, its declarations and its corpus, and
  NOTHING ELSE: no helper module, no function of its own. A piece
  that writes an engine input file is authoring; one that expands a
  value into keywords or files is a composite on the wrapper, and it
  carries only what the dictionary does not - a keyword the module
  already has is stated by its name on the body, never re-mapped
  through a named argument; one that reads a variable off a result is
  a primitive; what the module writes is its output table, never a
  template's choice; one that fetches is a fetcher and a DATA row
  names it; one that fails is a module-level error. `helpers/` holds
  ONLY a pure physics or numerics function none of those express - no
  fetch, no geometry, no file - and what it cannot compute it refuses
  by naming the input, knowing nothing about the run. A tool is `fetch`
  or `derive`; a third kind invents a schism to justify. DERIVE is a
  function over input, never a fetch: a standalone process that takes
  a layer or a value and gives one back, useful on its own outside any
  template, knowing nothing about slots. COERCION is what a slot does
  to what it is handed so it fits - small, scoped to that slot, run on
  ingestion, never exposed as a tool (a Point takes a pair or a named
  pick; the Atmosphere composite turns a dew point into vapour
  pressure and puts the series on the run's clock); a coercion may
  call a derive, never a fetch. The line: would anyone call it without
  the slot? Yes is a derive tool; no is that slot's coercion.
- GEOMETRY A CALLER STATES (a point, a polygon, a bbox), inside any input, is longitude/latitude (EPSG:4326)
  unless it names its CRS; the code reprojects it to the run's frame, never the caller.
- SIMPLICITY: prefer the boring solution. Reuse an existing seam,
  convention, or pattern before inventing anything. Before adding a
  flag, mode, field, or knob: name who reads it - no reader, no
  feature. Do not add abstraction, generality, or configuration for
  futures nobody has asked for. Simplicity is never an excuse to skip
  correctness, gates, or the honest error path.
- Comments state constraints the code cannot express - an invariant, a
  gotcha, an external-system behavior. Present tense, about THIS code.
  Never: history, ADR/spec citations, attributions, milestones, dead
  systems, or claims about other code you have not verified. If a
  comment smells, suspect the code under it.
- Docstring shape (docs/CONVENTIONS.md), guidance and not a gate:
  three content lines for a function, a method or a class, five for a
  module. LLM-facing tool docstrings are product material - rich,
  front-loaded, citation-free. Private helpers get NOTHING unless a
  non-obvious constraint exists - if one needs a paragraph, it needs a
  better name or a split.
- Names and structure carry meaning; documents carry knowledge
  (docs/design per feature for structure and requirements,
  commit messages for provenance). ASCII hyphens only; no emojis.
- A decision is NATE's and lands as a dated entry in the rulings
  record. What the repo carries is the CONSTRAINT - a line here, in
  docs/CONVENTIONS.md or its docs/design page, or a comment at
  the line it governs - never the argument for it. If your change
  reshapes a feature, update its docs/design page in the same change.
