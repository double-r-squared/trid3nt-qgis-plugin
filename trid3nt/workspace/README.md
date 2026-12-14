# `trid3nt/workspace/` - the case and its models

The SDK's own front, used from plain Python: a case is a directory that holds
what its runs read and wrote, and a Model over one pinned template is set
by attribute, filled in this process and run under a runner of its own. Nothing here asks a person or
picks a source; the method is `docs/design/sdk.md`.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The door: `case`, `Case`, `Model`, `Form`, `Result`. |
| `cases.py` | The case folders under the case root, the only list of cases: `case.json` (id, title, area), create, list, find, rename, set the area, delete, the overview a client opens one by, and the zip export. |
| `checklist.py` | The plan's checklist: one `Row` per data slot, case-scope link, `...` and refused input - resolved (source and pin), needs pick, needs value, refused or blocked (on what) - carried on the plan's `Form`, whose text shows every row. |
| `case.py` | `case(path, strict=False)` -> a `Case`, the directory opened or created (a bare name is a folder under the case root; `case.json` is written). Registered-template attributes and `model(name_or_path)` make models. It exports and re-pins templates, copies outside data and supports `link(store)` and `pack()`; `help()` lists the templates and bare entries it can open. |
| `deck_state.py` | Encode reviewed state as a JSON graph and rebind it to pinned declarations and local files. |
| `link_lock.py` | Verify link value bundles, publish retained files under the case hold and sweep unreferenced managed checkpoints. |
| `lock.py` | `Lock`: `trid3nt.lock`, every fetch read through it and pinned under `data/` by sha256, each pinned file and template source checked on read; `Lock.edited` and every save hold an exclusive file lock between processes. |
| `model.py` | `Model` declares inputs by attribute and resolves them in `run()`. A `Result` carries a checked plan, a typed stop or the published run. `run(plan=True)` stages and stops before solving. `help()` lists inputs and keywords, and `help(name)` describes one name. |
| `pending.py` | A template choice expands the direct case.py declaration before the named model plans. |
| `run_messages.py` | The shared reviewed-run instruction, event (with its VERBOSE level per kind) and Stop messages. |
| `runner.py` | The runner: one process per run supervising its solve in a child interpreter (`run_child`, the child's `main`), the SDK run's detached start, its lease `runs/<run_id>/runner.json`, the wait, re-attach, cancel from outside, the ephemeral beat and the loop-safe `blocking` entry. |
| `runs.py` | The run log, its printer, cancellation and indexed segment handles with checked continuation state. |
| `run_store.py` | The remote child's store: the runner's own case folder, reading a pinned object from the bundle after its sha256 is checked and refusing any other it did not write. |
| `script_run.py` | Pickle a deck against its pinned template and rebind it, request stage-dependent reviews from the host, and hold the reviewed run a script child reports through. |
| `study.py` | Run PEST++ stages, save and read immutable named studies, and reproduce their resolved decks on application. |
| `template.py` | Load pinned declarations without tool registration and describe upstream drift and its fix. |
| `version.py` | Recreate the model held by a version and verify its finished deck and mesh pins. |
| `view.py` | The matplotlib backend of the display interface: recorded rasters, vectors, mesh datasets and charts as figures, and bounded PNGs for the case. |
