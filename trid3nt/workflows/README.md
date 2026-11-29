# `workflows/` - the template runtime and the engines

A workflow is a declaration: one `INPUTS` class body over one engine
module. A fill puts a value into each input, which accepts or rejects it; a
READY fill launches on an explicit act, and the engine's run is straight-line
code in one order - full fill, mesh, settle, one review, solve. `runtime/` is the template bodies and the machinery that runs them, `solver/` is the one executor, and each engine package holds the templates that
speak it and the one file that specializes the executor to it.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | Exports nothing; importing it registers each engine's local solve spec. |

## Subfolders

| folder | what it is |
| --- | --- |
| `runtime/` | The template runtime - the producer a row names, the fill, the skeleton and the run's records. See below. |
| `solver/` | The one executor, which knows no engine: `solver.py` (the box - launch, supervise, poll, dispatch-and-wait, download a result), `solve_progress.py` (the live cards of a solve - the Dispatch and Sim cards and the progress heartbeat on the Sim card), `code_provenance.py` (which code produced a run), `diagnostics/` (the one `read_run_diagnostics` dispatcher; each engine registers its own parser), `corpus.yaml` (routing phrasings). |
| `telemac/` | The TELEMAC engine: the module wrappers, the templates over them, the code that fills a template, holds it for review and runs it, and the one engine file the executor is specialized by. Has its own map. |
| `modflow/` | The MODFLOW engine: the engine file the executor is specialized by (image, exit verdict, metrics, solve path), its diagnostics parser, its typed errors, `workflow.py` (the door a template hands its declarations to: mesh, the sheet written, validated and staged under one review, solve, publish), `modules/` - the gwf, gwt and gwe wrappers over the runtime surface, each its dictionary and what a solved run writes - `authoring/` and `templates/` (one package per question). Nothing is re-exported from the package door. |
| `geoclaw/` | The GeoClaw engine: the engine file the executor is specialized by (image, exit verdict - the worker's own sentences, because GeoClaw's `stop` exits 0 - metrics, solve path), its diagnostics parser, its typed errors, `modules/` - the one `geoclaw` wrapper over the runtime surface, its dictionary extracted from Clawpack's own Data classes. Nothing is re-exported from the package door. |
| `pestpp/` | The PEST++ engine, a study engine whose trials run a model the study directory carries: the engine file the executor is specialized by (image, exit verdict - the manager's exit code and the tool's completion marker and artifacts - metrics, solve path), `staging.py` (a study directory staged with its control file as `pestpp.pst` and checked against it), `outputs.py` (the output table: phi per iteration, the parameter ensemble, the residuals per observation, the Morris sensitivity), `modules/` (the one `pestpp` wrapper: its dictionary of the release's control options, extracted from the manual and the binary's own records, and the options it locks), `authoring/` (`pestpp/authoring/control.py`, the keyword-format control file and its tables; one piece per engine a study calibrates - `pestpp/authoring/modflow.py`, a study over a finished MODFLOW deck: multipliers in its arrays' own control records or pilot points laid by its trial, heads observed at wells, the calibrated run solved and published as MODFLOW publishes one), `workflow.py` (the workflow for the `calibrate` study: the finished run's engine picks its piece, an engine with none refusing; the deck, the study's files, the review, the ranking, the ensemble study, the calibrated run), `pestpp/helpers/geostat.py` (pyEMU's ordinary kriging factors and geostatistical prior covariance), `pestpp/weights.py` (each target's sigma off the accuracy its record cites, a gauge zero's in quadrature, the not_cited group, the user's sigma per group, and the widening after the fit), `charts.py` (phi, residuals, multiplier ranges), `pestpp/optimization.py` (the `optimize` study, its typed outcome and explicit native re-solve), `pestpp/authoring/optimize.py` (WEL decisions and native OBS forecasts), `pestpp/tradeoff.py` (the `tradeoff` study, its feasible non-dominated set and one-candidate re-solve), `pestpp/authoring/tradeoff.py` (several native OBS objectives with their senses and the PESTPP-MOU search), `pestpp/resolve.py` (an explicit decision vector written into the pinned deck and solved natively), `pestpp/assimilation.py` (the `assimilate` sequential-DA study, its forecast/analysis reader and charts), `pestpp/authoring/assimilate.py` (ordered cycle windows, the three cycle tables and dynamic state linkage), `templates/` and its typed errors. |
| `epanet/` | The EPANET 2.2 engine, water distribution networks: the engine file the executor is specialized by (image, exit verdict, metrics, solve path), its typed errors, `modules/` (the one `epanet` wrapper: its dictionary of the release's `.inp` keywords, extracted from the manual, and its bounds), `authoring/` (`native.py`, a `.inp` imported or authored through WNTR with keyword overrides; `staged_check.py`, the check that refuses a broken network by name), `bare.py` (the bare `epanet` entry) and `templates/`. |
| `swmm/` | The SWMM 5.2 engine, stormwater and drainage networks: the engine file the executor is specialized by (image, exit verdict, metrics, solve path), its typed errors and `modules/module_input/` (the dictionary of the release's `.inp` options, report flags and sections, extracted from the solver's own source). |

## `runtime/` - the template runtime

| file | what it is |
| --- | --- |
| `runtime/__init__.py` | The runtime's public surface, and the only import a template needs. |
| `runtime/bare.py` | Shared registration, module lookup and native file handling for bare workflows. |
| `runtime/data.py` | What produces a row: the `Producer` a declaration names, the one word it is written with (`tool`), and the shape check a supplied artifact is held to. The declaration itself is `inputs/input.py`. |
| `runtime/docstring.py` | The registered tool's model-facing docstring, rendered from the declarations in two views (routing, full). |
| `runtime/errors.py` | The runtime's typed errors, each carrying the code the emitter renders. |
| `runtime/fill.py` | The fill: each input accepts, rejects with its remedies, is missing, or takes the module's own default; a sourced input is fetched and ingested before it accepts or rejects, and a name the template writes that nothing of the run is called is refused. Filling never launches. One loop answers every input off the workflow's one lookup and leaves one verdict each, with its origin and source. The run's ONE mapping - stated values, fetched rows, stage products, keywords - and `read`, its one read by plain name. |
| `runtime/provenance.py` | The provenance rows a run's layer carries, off the fill's verdicts: one per answered value, and one for an absent optional value stating what the run derives. |
| `runtime/journal.py` | The run journal's write side - one append-only JSONL line per completed run, its inputs in one map by name (value, origin, source), plus the SDK template path and pins, and the outputs and choices channels a run writes into; the note and coverage channels are `inputs/run_notes.py`, and the read side is `store/journal.py`. |
| `runtime/match.py` | The one source ranker: a Need, the rows that survive it and the coverage they hold, returned as data to the fill and to `find_sources`. |
| `runtime/script.py` | Captures accepted review edits and fetched values for the live host. Invokes that host on the staged deck before solving. |
| `runtime/resolution.py` | Resolution sensitivity: which of a run's published reads a coarse mesh gets wrong, and which way. |
| `runtime/run_output.py` | The run's persisted chart spec and metrics, written under its own prefix so the output outlives the turn that emitted them. |
| `runtime/workflow.py` | The workflow SKELETON and the registration factory: fill, launch a READY fill in two halves - `prepare` to the written, checked deck and its card, `solve` of that `Deck` - post, publish, and the synthesized tool signature. Case declarations build through the same factory with tool registration held. |
