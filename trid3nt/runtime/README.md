# `runtime/` - the template runtime

The producer a row names, the fill, the skeleton and the run's records: the machinery that runs a template over an engine.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The runtime's public surface. |
| `bare.py` | Shared registration, module lookup and native file handling for bare workflows. |
| `chains.py` | Evaluate declared SDK data links by dependency, verify replay and record scoped evidence. |
| `data.py` | What produces a row: the `Producer` a declaration names, the one word it is written with (`tool`), and the shape check a supplied artifact is held to. The declaration itself is `inputs/input.py`. |
| `docstring.py` | The registered tool's model-facing docstring, rendered from the declarations in two views (routing, full). |
| `errors.py` | The runtime's typed errors, each carrying the code the emitter renders. |
| `fill.py` | The fill: each input accepts, rejects with its remedies, is missing, or takes the module's own default; a sourced input is fetched and ingested before it accepts or rejects, and a name the template writes that nothing of the run is called is refused. Filling never launches. One loop answers every input off the workflow's one lookup and leaves one verdict each, with its origin and source. The run's ONE mapping - stated values, fetched rows, stage products, keywords - and `read`, its one read by plain name. |
| `interface.py` | Compile values on a bare engine interface into its workflow's typed inputs, module body and reads. |
| `provenance.py` | The provenance rows a run's layer carries, off the fill's verdicts: one per answered value, and one for an absent optional value stating what the run derives. |
| `journal.py` | The run journal's write side - one append-only JSONL line per completed run, its inputs in one map by name (value, origin, source), plus the SDK template path and pins, and the outputs and choices channels a run writes into; the note and coverage channels are `inputs/run_notes.py`, and the read side is `store/journal.py`. |
| `match.py` | The one source ranker: a Need, the rows that survive it and the coverage they hold, returned as data to the fill and to `find_sources`. |
| `scratch.py` | Case-scope data links resolved without a model: read off a case.py namespace, auto-bound to the one free slot they fit, pinned in the lock, resolved where the case plans or `link.resolve()` asks. |
| `script.py` | Plans the live case with `run(plan=True)`, presents its script diff and verifies the approved script, lock and deck before handing the snapshot to the runner. |
| `segment.py` | Validates the duration values stated for segment and runner limits. |
| `resolution.py` | Resolution sensitivity: which of a run's published reads a coarse mesh gets wrong, and which way. |
| `run_output.py` | The run's persisted chart spec and metrics, written under its own prefix so the output outlives the turn that emitted them. |
| `workflow.py` | The workflow SKELETON and the registration factory: fill, launch a READY fill in two halves - `prepare` to the written, checked deck and its card, `solve` of that `Deck` - post, publish, and the synthesized tool signature. Case declarations build through the same factory with tool registration held. |
| `module.py` | The engine-neutral module surface: a keyword dictionary of slots, composites and outputs, and the wrapper metaclass. |
| `primitives.py` | One read a template asks for: the primitive, what the engine measured, and the format it is delivered in. |
| `review.py` | The review card: the sheet as the rows a person reads and edits, and the hold that proceeds on it. |
| `sheet.py` | The sheet: a module's slots, what filled each one, and the two acts on it. |
