# `solver/` - the one executor

The executor knows no engine: an engine file specializes it. Each engine registers its own diagnostics parser.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The executor's package door. |
| `solver.py` | The box: launch, supervise, poll, dispatch-and-wait, download a result, and the on-demand import of the engine a run names. |
| `tool.py` | `run_solver` and `wait_for_completion`, the two solver tools over the box. |
| `solve_progress.py` | The live cards of a solve - the Dispatch and Sim cards and the progress heartbeat on the Sim card. |
| `code_provenance.py` | Which code produced a run, and whether that code has moved since. |
| `cores.py` | The cores a run has: this box's for the daemon's own work, the docker host's for each solver container. |
| `images.py` | The image an engine runs in, by digest: a tag resolved once into the case's lock, every launch reading the pin. |
| `image_script.py` | One round trip through an engine's own image: a script in, a rundir out. |
| `staging.py` | What the box receives: the authored run directory, uploaded, and its manifest. |
| `stop.py` | A stopped solve: the user's stop as it travels up from the wait to the workflow that publishes what the run wrote, and how a container's stop ended. |

## Subfolders

| folder | what it is |
| --- | --- |
| `diagnostics/` | The one `read_run_diagnostics` dispatcher; each engine registers its own parser. |
