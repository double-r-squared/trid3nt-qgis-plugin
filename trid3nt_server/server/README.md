# `server/` - the daemon core

The connection loop, the turn engine, tool dispatch and session state. This
package holds what is true of the process rather than of any one question: which
sockets are open, which turn is running, what a tool call is allowed to do and
where its results go.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The core's door; the subpackages below hold the working parts. |
| `config.py` | Environment-knob readers, each a pure `env -> value` read taken live. |
| `errors.py` | `ToolNotFoundError`, the dispatch path's refusal of a name nothing registered. |
| `spatial.py` | The zoom-to helpers: the bbox the camera snaps to for a result, deduped against this turn. |

## Subfolders

| subfolder | what lives there |
| --- | --- |
| `dispatch/` | One tool call end to end: AOI, emission, result summaries and persistence. `case_script.py` publishes the approved snapshot and a PEST++ study's own script. `case_run.py` is the chat `run` and `wait` tools: plan case.py, ask the run gate once, start the run, wait on it. `script_child.py` hands the snapshot to the SDK runner's supervisor (`trid3nt/workspace/runner.py`), which executes the script's `run()`. The daemon routes deferred study reviews and forwards progress and outputs. `remote_run.py` links portable runs and relays the same messages on the authenticated runner WebSocket. |
| `protocol/` | The wire: authentication, the connection registry, the message handlers, the HTTP door (the library and the data routes) and the accept loop. |
| `session/` | What one connection holds - the case it is on, its persistence handle, its mutable state. `session/case_watch.py` watches the open case's case.py (mtime + sha256) and plans an edit made outside the daemon through the session's emitter. |
| `turn/` | The turn engine: the model stream, its compaction card, the wire envelopes it produces, and the case bookkeeping around it. |
