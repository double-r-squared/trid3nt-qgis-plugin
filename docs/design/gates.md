# gates -- the one question a person answers

Everything the system used to ask is exactly one of three outcomes. Nothing else asks: no rows to edit, no forms,
no drawing, no revise rounds. A value is changed in `case.py` (by the person or the model), never on a card.

1. GATE - a question answered yes/no, or by one of a list. `gate(question, options=("yes", "no"), *, warnings=())`
   in `trid3nt/inputs/review.py`. A ranker's ordered list is the list; a choice is the person's, never a default.
2. WARNING - something noticed along the way (a datum move made, a download estimate, a mesh probe, a keyword value
   taken from a module's dictionary). `warn(text, hint=None)` journals it on the run and feeds it forward: it is shown
   above the next gate and logged by the SDK. A warning never stops anything.
3. REFUSAL - a missing value (a point, a shape, a `...`, a reach length, a key) or an impossible one. A typed error
   naming what is missing and where (the case.py line) and a `hint` that nudges the next step (the form it needs,
   the ranked options, the setting that loosens it). `DeclarativeError` carries `hint`; a value is never assumed.

## Who answers

- The plugin (chat): one widget - the question, its options as buttons (yes/no) or a list, the warnings above it.
  The wire is one pair: `gate-request` (server to plugin: `gate_id`, `question`, `options`, `warnings`) and
  `gate-answer` (plugin to server: `gate_id`, `answer`, one of the options). `trid3nt_harness/inputs/gate/ask.py`
  registers how a gate is shown (`register_gate(show=...)`) and parks the turn until the answer returns.
- The SDK: nothing prompts. `m.run()` is the yes to running: `confirm_run` returns where no host is registered and
  logs the warnings it would have shown. Any other gate is a refusal `GATE_ANSWER_REQUIRED` whose hint lists the
  options and the case.py line to write, so the next run carries the answer. A rerun with the answers in case.py
  meets no gate and no refusal.
- Settings loosen: AUTO (the person's one boolean, never stated by a call or a run) answers yes to yes/no gates. A
  choice from a list is never answered by AUTO. The Settings dialog uses a direct settings action which asks with `always`.
- Unattended (the SDK's model, a run's child): the person's AUTO setting is never read; yes/no is yes and a choice
  refuses naming its options.

## What is a gate, a warning, a refusal

An om2d build counts unresolved domain parts, island rings and recorded cuts.
The count travels with the accepted mesh and produces one warning naming the
finest-edge parameter. Its valid range is finite and greater than zero.

| thing | outcome |
| --- | --- |
| run this? (whole case, a PEST++ study before its solve, a native deck) | GATE yes/no, asked once over the planned case; AUTO answers yes; the SDK's `m.run()` is the yes |
| Settings dialog change | GATE yes/no, always asked |
| which finished run a tool takes (several in the case) | GATE one of a list; unattended refuses naming them |
| which coverage repair | REFUSAL naming the shortfall; the ranked repairs are applied in case.py (`Source.apply_coverage`), not asked on a gate |
| datum move; unstated keyword taken from a module's dictionary; storm fixes the writer defaults; mesh probes | WARNING (made, labeled, written into case.py where it is a move) |
| download size | WARNING from the SDK fetch ("about N MB", the source row's estimate); no download is refused for size |
| mesh over `MESH_MAX_NODES` or `SOLVE_BUDGET_S` | REFUSAL (`MESH_TOO_LARGE`, `SOLVE_OVER_BUDGET`) naming the estimate, the limit and the setting |
| `...` in case.py; a point or shape not stated; a river reach length | REFUSAL (`CASE_VALUE_REQUIRED`, `POINT_REQUIRED`, `REACH_LENGTH_UNSTATED`) |
| a key a source needs | REFUSAL `KEY_REQUIRED` / `KEY_REJECTED` naming the key and the plugin's Settings (Keys) |

## The run gate in chat

The chat `run` tool (`server/dispatch/case_run.py`) plans the open case's case.py, stages and checks its deck, asks
`confirm_run` once, then verifies that case.py, its lock and the staged deck are still what the gate was asked about
before it publishes and starts the byte-identical snapshot; `wait` follows the started run to its end. A change under the question re-plans and asks again. Engines that fill a sheet
outside a managed script (`runtime/review.py::fill_sheet`) ask the same gate after the deck is written and checked,
so a yes is followed by the solve alone. A reviewed study's child asks its host the same way
(`workspace/script_run.py::study_run_gate`, one `review-request` / `review-response` message pair over the run
channel).

## The mesh

`mesh/gate.py` builds the demanded mesh. With AUTO off the mesh is put on the map and its probes are warnings that
ride with the run gate; AUTO builds inline. A mesh is defined by its recipe in the case declaration; a change to it
is a change to case.py, and the mesh is rebuilt from it. A build runs in a child forked from multiprocessing's
forkserver (`session.py`), never a fork of the threaded daemon, which would copy any lock another thread held and
could wait on it forever. A stated size (om2d's `h0`, Triangle's `maximum_area`, the lattice's `resolution_m`) whose node estimate passes
`MESH_MAX_NODES`, or whose solve estimate passes `SOLVE_BUDGET_S` (off, 0, by default) refuses before anything is
built (`mesh/inputs.py::check_size`); no size is derived from a limit, a data cell or a default.

## Invariants

- ONE gate. A card contract, a gate loop or a tool surface of a caller's own is a defect.
- A DECLINE IS NOT AN ERROR: a no raises a `UserDeclinedError` (or the run gate's `USER_INPUT_CANCELLED`); the step is
  marked cancelled, the model is told the answer was no, and the tool's retry budget is untouched.
- A TIMEOUT IS NOT A DECLINE: `CONFIRMATION_TIMEOUT`, the step failed, the narration says the gate expired unanswered.
- The model never invents physics for an input nothing measures: such an input declares no default, and the fill
  refuses it unstated.
- A key is entered in the plugin's Settings and nowhere else; no tool argument carries one.
- A borrowed provider row names the credential it needs; the session resolves it in its own credential store and
  attaches it as the uri's `authcfg=` token, so a key never reaches the wire, a log or the daemon.
