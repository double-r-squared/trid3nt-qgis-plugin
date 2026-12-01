# `trid3nt/workspace/` - the case and its models

The SDK's own front, used from plain Python: a case is a directory that holds
what its runs read and wrote, and a Model over one pinned template is set
by attribute, filled in this process and run under a runner of its own. Nothing here asks a person or
picks a source; the method is `docs/design/sdk.md`.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The door: `case`, `Case`, `Model`, `Form`, `Result`, `Failure`. |
| `case.py` | `case(path, strict=False)` -> a `Case`, the directory opened or created. Registered-template attributes and `model(name_or_path)` make models. It also copies and re-pins templates, copies outside data and supports `link(store)` and `pack()`; `help()` lists the templates and bare entries it can open. |
| `deck_state.py` | Encode reviewed state as a JSON graph and rebind it to pinned declarations and local files. |
| `link_lock.py` | Verify link value bundles, publish retained files under the case hold and sweep unreferenced managed checkpoints. |
| `lock.py` | `Lock`: `trid3nt.lock`, every fetch read through it and pinned under `data/` by sha256, each pinned file and template source checked on read; `Lock.edited` and every save hold an exclusive file lock between processes. |
| `model.py` | `Model`: the one lookup by attribute, set checked by each input's own accept, `strict` and `steps` (the coverage steps it states over its template's), `fill()` -> `Form` (the verdicts, per-input ranked fetch requests and stated steps, each input's coverage and the warnings an unresolved shortfall leaves, and the written, checked deck), `run()` -> `Result` or `Failure` (the solve of that deck while it is current, under its runner, re-attached to or returned where the model is unchanged), unattended, in its case directory, each writing its row of the lock; `help()` lists its inputs and stated keywords, and `help(name)` returns one name's full description. |
| `run_messages.py` | The shared reviewed-run instruction, event (with its VERBOSE level per kind) and Stop messages. |
| `runner.py` | The runner: one process per run supervising its solve in a child interpreter (`run_child`, the child's `main`), the SDK run's detached start, its lease `runs/<run_id>/runner.json`, the wait, re-attach, cancel from outside, the ephemeral beat and the loop-safe `blocking` entry. |
| `runs.py` | The run log: `runs/<run_id>/log.jsonl` written by whatever runs it, the printer that shows the same events as far as VERBOSE says, and `Runs.log(run_id, level)` and `Runs.cancel(run_id, force)` behind `case.runs`. |
| `run_store.py` | Verify pinned served reads for the remote child and track its writes. |
| `script_run.py` | Pickle a deck against its pinned template and rebind it, request stage-dependent reviews from the host, and hold the reviewed run a script child reports through. |
| `study.py` | Run PEST++ stages, save and read immutable named studies, and reproduce their resolved decks on application. |
| `template.py` | Load pinned declarations without tool registration and describe upstream drift and its fix. |
| `version.py` | Recreate the model held by a version and verify its finished deck and mesh pins. |
| `view.py` | The matplotlib backend of the display interface: recorded rasters, vectors, mesh datasets and charts as figures, and bounded PNGs for the case. |
