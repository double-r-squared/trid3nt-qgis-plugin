# gates -- the one card a person answers before a run

`trid3nt_harness/inputs/gate/` is where a turn waits on a person. Its files are
listed in that folder's README; this page says how the one card works.

## Who asks

The SDK never asks a person itself. Its review and its draw ask the gate
registered on `trid3nt/inputs/review.py` (`register_gate`), which owns the card's
types (`GateCard`, `ReviewOutcome`, `DrawOutcome`) and the decline every card
cancel raises (`UserDeclinedError`). Importing `trid3nt_harness` registers this
folder's machine there, so the daemon asks exactly as below. With nothing
registered nothing asks: `auto` proceeds with every input labeled, and a review
that would ask refuses `NO_SESSION` by name, at the fill for a workflow. The
confirm engine (`confirm.py`) sends its cards through the one send the daemon
registers (`register_wire`); the harness imports nothing of the daemon.

## One gate machine

`gate_input_review` (`input_review.py`) presents, asks and accepts every
user-gated thing. A caller with a thing of its own under review hands it three
callbacks and nothing else:

- `present` - the round's card with its lines, sheet of rows and optional case script diff.
- `apply_revision` - a reply's edits taken as a change to that thing, after
  which the card is drawn again.
- `blocked` - what keeps a proceed from launching, in words; a proceed while it
  answers anything launches nothing and the card is drawn again.

The workflow projects its current verdicts, source choices, and coverage into
the SDK run plan for the card. A case script revision assigns the new values
and calls `run(plan=True)` to stage a fresh deck and update the diff. The proceed check verifies
the script, lock and staged bytes. A change blocks that proceed and opens
another round over the rebuilt case. The runner executes the approved
snapshot, whose `m.run()` verifies the handoff before solving.

The mode is the person's alone: the boolean `AUTO` setting (off by default: the run pauses for a person; on: the system proceeds without one),
changed at user level in Settings. No call carries it and no run states it: a call naming
`input_mode` refuses as an unknown argument, and a `settings: AUTO` statement on a run
or a `set_config(scope="run")` refuses by name. Auto launches a ready run at once;
user-gated parks the turn on the card, and with no live session to present on it
refuses by name rather than runs. A gate that must always ask (`set_config`, the key ask,
the inputs card) forces `user_gated` over the setting. A workflow says that refusal at its fill
(`NO_SESSION` on `AUTO`), before any unstated row is fetched or a mesh built; the
gate's own is what a tool with no workflow gets. A caller with no person to ask - the
SDK's model - holds its run `unattended` (`review.py`): every gate proceeds with its
inputs labeled, nothing is drawn, nothing refuses `NO_SESSION`, and the AUTO setting is
never read. An explicit `...` on a case declaration uses the registered
input asker when one exists. A missing value without an answer produces a
typed refusal naming its source location.

## The inputs card

A direct run (`!run <tool>`) of a tool NO workflow stands behind that leaves an
input out, or states one its accept rule refuses, opens the inputs card
(`cards/run_inputs.py`). A workflow opens none: its fill judges every input
inside the run, for a direct run and a model call alike, and a fill that is not
ready refuses by name.

- One row per open input. A row's dropdown lists EXACTLY what that input's
  accept rule takes (`inputs/accept.py`): the case layers the input's own
  ingestion accepts, shown by name and keyed by id - the ingestion of the slot
  the tool annotates the parameter with (`build_mesh`'s `extent: Annotated[Any, EXTENT]`); an enumerated input's own
  values - `build_mesh`'s mesher lists the registered mesher roster; a typed
  input is a text field.
- A pick is a fill of that one input: it goes through the same accept rule and
  the redrawn card shows it taken, or refused with the reason on its row.
- READY is nothing refused and nothing required (no default) missing. Run on a
  ready card is the launch. Run short of ready launches nothing: the card is
  drawn again, its title ending `Run waits on <input> (refused|required)`.
- Cancel launches nothing (`USER_INPUT_CANCELLED`); a card left unanswered past
  its deadline expires as a timeout, never as a decline; six rounds without a
  ready Run refuse the run unlaunched.

## The key card

A keyed source the provider asks a key for - none stored, or the stored one refused (`KEY_REQUIRED`,
`KEY_REJECTED`, read in one place off the provider's own 401/403/498/499 answer) - is asked of the person
on a card (`cards/key_ask.py`) and the call runs once more.

- One row, named by the credential, drawn masked (`ParamSheetRow.secret`: `required` or `rejected`).
  A link shows only when the provider's own answer carried one.
- The plugin keeps the typed key: QgsAuthManager, then `secret-add`, before the reply. The reply is a
  decision with no value, so the key never rides the confirmation, the chat or the model.
- READY is a key held that differs from the refused one; a proceed short of it redraws the card.
- Cancel is a decline (`USER_INPUT_CANCELLED`), not an error. The retry is once: a key refused again
  surfaces as `KEY_REJECTED` to the model, which relays it and never asks for the key in chat.
- A fetch nested in a workflow re-runs under the whole tool call; the cache makes the repeat cheap.

## The mesh on the gate

`mesh/gate.py` builds the round's card for a mesh under construction and
hands it to the same gate: under user-gated the built mesh is presented as an
editable layer with its numeric probes as the card's lines; its rows are the
size word, the recipe ops (read-only - `mesh_op` writes one), the revert and a
hand-edited layer to adopt. Proceed accepts the mesh, a revision rebuilds and
re-presents, cancel refuses the run.

A mesh builds in a child forked from multiprocessing's forkserver (`session.py`),
never a fork of the threaded daemon, which would copy any lock another thread held
and could wait on it forever. The forkserver is a fresh single-threaded interpreter
that imports the tool registry once, so a build starts without re-importing it, and
the next build starts it again when it has died. It keeps the environment and cores
of its own start, so each child is handed the run's context as it is at the build -
its bound context variables that pickle, stated settings, session keys, environment
and CPU affinity, which `LOCAL_CORES` then bounds - and a mesh input that cannot
cross refuses `MESH_BUILD_INPUT_UNCROSSABLE`. A cancelled turn kills the child's
process group and keeps nothing. In AUTO and user-gated
alike, a build whose estimated node count (the domain's area over one
equilateral-triangle node's share of it, every element at the finest edge)
passes the `MESH_MAX_NODES` setting refuses before building, naming the
estimate, the limit and `mesh_resolution_m`; with no edge stated, the mesh takes
the finest edge that estimate fits under the setting (the estimate inverted),
never finer than the finest data, and the run notes say so. The setting is
overridden like any other. User-gated, a stated edge over the limit is an ask on the
mesh's own gate instead, with nothing built: proceed builds it as stated, a
`resolution_m` reply (prefilled with the finest edge that fits) builds that and the
run notes say so, cancel refuses; AUTO has no one to ask and refuses.

Where the engine hands the mesh a solve estimate (TELEMAC 2D: the estimated nodes, the run length
over the step the settle derives for that edge, and the cores the solve has) and `SOLVE_BUDGET_S`
is set (off, 0, by default; meant for quick test runs), the setting bounds the edge the same way: unstated, the edge is the finest that fits
both limits and the run note names the one that set it; stated over the budget, user-gated asks
and AUTO refuses `SOLVE_OVER_BUDGET` naming the estimate, the budget, `mesh_resolution_m` and the setting.

## Invariants

- ONE gate machine. A card contract, a gate loop or a tool surface of a
  caller's own is a defect.
- A DECLINE IS NOT AN ERROR: a cancel raises a `UserDeclinedError` carrying the
  card's own code; the step is marked cancelled, the model is told the card was
  declined, and the tool's retry budget is untouched.
- A TIMEOUT IS NOT A DECLINE: `CONFIRMATION_TIMEOUT`, the step failed, the
  narration says the card expired unanswered.
- The rule that validates an input is the rule that fills its dropdown; nothing
  is listed per tool.
- A key is entered on the key card or in Settings and nowhere else; no tool argument carries one.
- The model never invents physics for an input nothing measures: such an input
  declares no default, and the fill refuses it unstated before any card opens.
- A borrowed provider row names the credential it needs; the session resolves it in its own credential store and attaches it as the uri's `authcfg=` token, so a key never reaches the wire, a log or the daemon. A row whose credential nothing stored refuses by name toward the keys form.
- A key a source needs is stated once, on the source's own row (name, label, env var); the resolver takes the session's pushed key first, then the row's env var.
- The mesh recipe is the one mesh-defining object: no record, no edit chain. A change swaps the recipe and rebuilds the whole mesh; a hand edit is adopted and flagged, and a later recipe edit refuses rather than discard it.

Source confirmation and payload metadata use the resolved source entry after
`fetch` resolves a named source or request handle. A tool-choice pin can widen
declarations only within the callable tool registry.
