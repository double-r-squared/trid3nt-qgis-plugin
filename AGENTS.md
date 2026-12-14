# TRID3NT - agent charter

You are working in the TRID3NT repo: a QGIS plugin + local agent daemon
for AI-driven geospatial modeling. This page is the high-level map and
the laws. Your job's kickoff carries the context for the work; the code
and docs/design/ carry the structure. Read the design page of any
feature you touch before writing code.

## The map

- Three packages, imports one way: `trid3nt` imports neither other,
  `trid3nt_harness` imports `trid3nt` only, `trid3nt_server` imports
  both (`tests/contracts/test_package_imports.py` pins it). An upper
  package fills a seam the SDK owns by registering at start-up.
- `trid3nt/` - the SDK: `engines/<engine>/` (module wrappers,
  dictionary, authoring), `templates/<engine>/` (one yaml per template,
  plus templates not yet migrated), `runtime/` (fill and match),
  `solver/` (the one executor), `sources/` (data sourcing: records,
  router, readers, cache), `mesh/`, `routines/` (operations over
  layers), `tools/` (the session tools), `assist/` (case.py codegen
  and expansion), `workspace/` (case folders: `from trid3nt import case`),
  `render/` (the formats a product reaches the map in), `inputs/`,
  `credentials/`, `settings/`, `store/`.
- A tool is a declarative session action the model can invoke. A
  template, data source, routine or QGIS algorithm is an entry: searched
  in its catalog, ranked, and expanded into case.py.
- `trid3nt_harness/` - the control plane: LLM adapters (the ONLY place
  provider nouns appear), the input gate, tool search.
- `trid3nt_server/` - the daemon.
- `workers/` - solver images. Worker code is INERT until its image is
  rebuilt: absolute -f/context paths, check the new code is IN the
  image, smoke through the image.
- `contracts/` - typed contracts; `contracts/schemas` is regenerated,
  never hand-edited.
- `plugin/` - the QGIS dock. `tests/` - the offline suite (six slices,
  see law 1 and tests/README.md). `scripts/` - entry points. `docs/` -
  manual and design pages. `dev/` and `docs/local/` are gitignored
  (dev tools, canaries, ledgers).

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
   `venvs/agent/bin/python -m pytest <dirs>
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
   nothing. Gates are few and generic: the run gate answers yes/no and
   a ranked list is a choice; everything else is a warning (fed forward
   to the next gate) or a refusal (a typed error with a hint).
   Hand-wired emission or gating in a composer is a defect.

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

- Each kind of code has one home; find it in the code and the design
  page, and inherit it. Do not improvise structure.
- GEOMETRY A CALLER STATES (a point, a polygon, a bbox), inside any input, is longitude/latitude (EPSG:4326)
  unless it names its CRS; the code reprojects it to the run's frame, never the caller.
- SIMPLICITY: prefer the boring solution. Reuse an existing seam,
  convention, library or pattern before inventing anything. Before adding a
  flag, mode, field, or knob: name who reads it - no reader, no
  feature. Simplicity is never an excuse to skip correctness, gates,
  or the honest error path.
- Comments state constraints the code cannot express - an invariant, a
  gotcha, an external-system behavior. Present tense, about THIS code.
  Never: history, citations of specs or rulings, attributions,
  milestones, or claims about code you have not verified.
- Docstrings: guidance in docs/CONVENTIONS.md, not a gate. LLM-facing
  tool docstrings are product material - rich, front-loaded,
  citation-free.
- ASCII hyphens only; no emojis.
- A decision is NATE's. The repo carries the CONSTRAINT (a line in
  docs/CONVENTIONS.md, a docs/design page, or a comment at the line it
  governs), never the argument. If your change reshapes a feature,
  update its docs/design page in the same change.
