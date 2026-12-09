# Adding an engine

An "engine" is a real numerical solver the agent drives end to end: a declared
template assembles the run, the engine's **facade** routes the declared physics
process to the steps that author its deck, a **worker** runs the solver inside
its image, and a **postprocess** turns the raw outputs into published layers plus
the typed scalars the agent narrates from.

The live engine is TELEMAC (`trid3nt/engines/telemac/`), and it is the
precedent every path below names. This doc covers the two patterns:

- **Adding a template to an existing engine** (a new QUESTION the engine can
  answer) -- the common, cheaper case.
- **Adding a whole new engine** -- a facade, a worker image, and a postprocess.

The discipline for both (project norms):

- **Research the real pipeline first.** Ground the deck in how practitioners
  actually build this model, from primary sources, before writing code.
- **Smoke-first, local-first.** Prototype as a direct-call sandbox script against
  a tiny fixture, get the deck to converge, THEN promote to a registered
  template.
- **Deploy is not "commit".** A worker-image engine only runs after its image is
  rebuilt; a worker edit is INERT until then.

---

## Pattern A - a new template on an existing engine

A template is VALUES over one engine module, not a function: one `INPUTS`
class body, the module's keywords, the mesh ask, the placed reads and the
outputs (`docs/design/workflows.md`). It reuses the engine's facade, its module
wrappers and its worker. A template declares no data operation: data that does
not fit a slot is refused by name, naming the step that makes it fit. The seam
list, from the TELEMAC templates:

1. **The declarations** -- `templates/<engine>/<template>/declarations.py`: the
   value `Input` rows (each with where its value may come from, bounds, units and
   consequence tag) and the model-facing `DOC`. Nothing here executes.

2. **The template** -- `templates/<engine>/<template>.yaml`: one yaml
   document holding the bare model it is values over, the finds and literals
   it assigns to the inputs the engine's interface declares, keyword values and
   presets with their reasons, composites and outputs as named calls, the mesh
   recipe by name, and the search text. The engine's interface declares the
   inputs and its `vocabulary` names where each call and mesh recipe imports
   from. Model it on `templates/telemac/telemac_rain_on_grid.yaml`.

3. **The module** -- `engines/<engine>/modules/`: the wrapper over the
   engine's own dictionary, its composites and its output table. A keyword the
   module does not carry refuses by name.

4. **Discovery + wiring**:
   - the template file is found by its place under `templates/<engine>/`;
   - state the routing phrasings in its `search.queries` and run
     the retrieval-visibility check;
   - add a declaration test beside the other template tests, and a canary in
     `dev/testing/canaries.py`.

---

## Pattern B - a whole new engine

Each new engine adds, roughly in order:

1. **A result contract**: every result layer rides the shared `LayerURI` shapes
   in `contracts/trid3nt_contracts/execution.py`, and a run's headline layer is
   the `LayerURI` the mesh every published group rides on. An engine adds a
   subclass there only when a fetched layer carries typed fields of its own
   computed post-serialize. A product's
   STYLE row is not a contract: it is declared beside the template that draws
   it, referenced by that template's `OUTPUTS`.

2. **A worker** under `workers/<engine>/`: an `entrypoint.py` plus the deck
   builders. The worker is an ENGINE ROOM - a staged run dir in, results out, no
   network and no defaults of its own. Copy the shape from `workers/telemac/`.
   The engine is dispatched with `run_solver` from the agent side.

3. **A facade** at `engines/<engine>/workflow.py`: the `Workflow` subclass
   that owns the stages a run of that engine walks - fill, write, solve, read,
   publish - and the one engine file the executor is specialized by.

4. **A postprocess** that reads the raw solver outputs and returns the headline
   `LayerURI` (raster COG or vector), plus the results-mesh entry when the engine
   writes a native time-stepped mesh the client animates directly.

5. **Templates** on top of the facade, per Pattern A.

---

## The deploy seam

Engines run through `run_solver` on local docker; the image is resolved per
engine (`TRID3NT_<ENGINE>_IMAGE` env or the registered default). See
`workers/README.md` and `docs/site/engines.md`.

**Worker-image changes need a rebuild.** Build with the engine's build script
(`scripts/build_telemac_image.sh`) or the documented `docker build` line, then
smoke THROUGH the image and check its provenance. A code commit alone does NOT
update a built image. Server-side code (the template, the facade, the steps, the
contract, the postprocess) deploys by editing the tree + `make agent restart`.

---

## Smoke-first checklist

Before you register the template:

1. Research the real pipeline from primary sources.
2. Write a direct-call sandbox script that builds the deck against a tiny fixture
   and runs the solver locally; confirm it converges and the diagnostic quantity
   is physical.
3. Wire the postprocess -> headline `LayerURI`; render a proof (overlay the mesh
   wireframe in engine proof renders).
4. Only then register it, add the corpus queries, run the retrieval-visibility
   check, and add the canary + declaration test.
