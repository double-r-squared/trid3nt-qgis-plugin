# settings -- one home for the judgments a person may change

`trid3nt/settings/` carries every judgment the system makes that a person
could reasonably make differently: how far a hole is filled, how large a merge
may be, how long a card waits. A constant of that kind is never written in the
module that uses it; it is an entry in one dictionary, and the module calls
`setting("NAME")`.

## The dictionary

`settings/module_input/settings.json` is a keyword dictionary in the engines' own
format, read by `load_module_input`. A row's rubrique is its family (`bed`,
`notes`, `gate`, `render`, `mesh`, `server`, `model`, `search`, `storage`, `transport`), its help says what it decides, its default is the cited
default, and its `source` quotes where the default comes from; a default with no
published source says so (`TRID3NT engineering default.`). The range a value is
refused outside, and its unit, sit in `settings/module_bounds.json`, the same
sidecar the engines use. `search("settings", query)`
discovers entries; nothing else reads the dictionary for discovery.

A value may be a list of fixed length (`CLIP_PERCENTILES` is a low and a high
percentile); its range holds every item, and the dock takes it comma-separated.

`LOCAL_CORES` and `CONTAINER_CORES` take their default and range from the hosts' core counts, read when the dictionary is read, so the
dictionary file carries no number for them.

`MESH_MAX_NODES` and `SOLVE_BUDGET_S` are the mesh's two size limits: the nodes a build may hold and the wall seconds an engine's solve may take. Both are off by default (0): a long mesh build or solve is cancelled like any other run. Set, the node limit refuses a build estimated past it and the seconds limit is judged against the engine's own estimate.

`RETENTION` controls which data-chain artifacts the next successful SDK
fill retains. At 0 the lock keeps hashes and requests. At 1, the default, it
also keeps fetched originals. At 2 it keeps all link results. An explicit
`to=` always keeps the result. A fill may sweep a formerly retained managed file
when no current or archived pin references it.

`RETENTION` also sets the continuation states a case keeps (`runs/<run_id>/restart_domain.slf`): at 0 none, at 1 the
newest of each model and engine, at 2 all. The state a finished segment would leave is pruned as its record is written,
so at 0 `runs[-1].state()` refuses `RUN_STATE_GONE`. Products are never pruned.

`CASES_ROOT` is the one directory case folders live in; empty is the `cases` folder of the config home. A bare name
passed to `case()` is the folder of that name there. Only the person sets it.

`RELEASES_ROOT` is the one machine-wide folder published data releases are downloaded into (immutable archives with a DOI
and a sha256, never expired); empty is the `releases` folder of the config home. A case holds what it cut out of a
release, never the release. Only the person sets it.

A name is spelled once. A judgment two modules used to hold separately (the
gate card's time-to-live and rounds, the bed interpolation, the observation
window) is one entry both read.

## Startup values

The daemon reads a few values once, when it starts: `AGENT_HOST`, `AGENT_PORT`, `AGENT_LOG_FILE`, `DOCKER_HOST`,
`HEADLESS_QGIS`, `MODEL_PROVIDER`, `MODEL_BASE_URL` and `MODEL`. Each is a row of the dictionary whose default is what
`scripts/start_agent.sh` used to state, read by `settings.startup(name)`: the user's file, else the default; no
environment variable states one. The model picker writes `MODEL_BASE_URL` and `MODEL` into the user's file. The rows
are the person's own: no run states them, and the secrets (keys, the store's secret pair) stay in `.env.local`, never a row.
`startup` reads the dictionary's table alone, as the two core rows ask docker, which the daemon points at its engine first.

`VERBOSE` (0, 1 or 2) is how much a run in the caller's own process prints; the run's log in its case is never filtered.

`EPHEMERAL` (off by default) ties an SDK run to its waiter's beat; `EPHEMERAL_BEATS` is how many two-second beats the
waiter may miss before the run stops gracefully (`docs/design/sdk.md`, The runner).

## Three levels

A value is the run's if the run states it, else the user's file, else the
dictionary default:

| level | where it lives | how it is stated |
|---|---|---|
| default | `settings.json` in the package | - |
| user | `<TRID3NT_HOME or ~/.trid3nt>/settings.json`, a mapping of names to values | `set_config(scope="user")`, or Settings in the dock |
| run | the run | `keywords={"settings: FILL_MAX_DISTANCE": 200}` on a template call, or `set_config(scope="run")`, which binds the session's next run |

`settings.setting(name)` is the one reader. It journals every read on the run
in progress with the level it resolved at; the run's journal line carries them
as `settings: [{name, value, level}]`, beside its outputs. A `settings:` keyword
is taken out of the keyword floor at the fill and held to its entry; a value
outside the range is a refused keyword, never a run.

Coverage choices write `FILL_ALGORITHM`, `FILL_MAX_DISTANCE`, and the merge
seam width `MERGE_BUFFER_CELLS` as literal arguments marked `# from settings: <name>`. An explicit argument
can be edited for that link, and its value holds when the settings change.

## Changing one

`set_config(name, value, scope, reset)` is always gated: a value outside the
entry's range refuses before any card opens, then the one input-review gate
presents a one-row card with the name, the value in force and its level, the new
value, the scope and what the entry decides. The person may edit the value on
the card (held to the same range); only a proceed writes. The dock's Settings
list reads `GET /api/settings`, never the file, and its Set and Reset run
`set_config` through the direct-invocation seam (`dev-tool-invoke`), so they open the same card.

## What is not a setting

A value a source, an engine or a format fixes; a bound that is a fact of the
world; a wire constant; an internal limit a person has no reason to change (a
registry cap, a poll interval, a drain timeout, a heartbeat), which is one
constant in one module. Environment variables stay for deployment and secrets:
a variable that steers a setting is removed when the setting lands, and one that
steers an internal limit becomes the constant.


## Remote runner deployment

Set `TRID3NT_REMOTE_RUNNER_URL` on the submitting daemon to the runner's
WebSocket base URL. An empty value selects the local reviewed child. Use
`wss://` through a TLS endpoint between machines. A same-machine test can use
`ws://` on loopback.

Set `TRID3NT_REMOTE_RUNNER=1` on the receiving daemon to enable its
`/runner` endpoint. The endpoint is disabled by default. Provision the same
dedicated `TRID3NT_REMOTE_RUNNER_TOKEN` in the two daemon environments through
the credentials resolver. The runner credential authorizes execution from its
paired peer. Keep it separate from the plugin's daemon token.

The two daemons use the same shared object store settings (the one a case is linked to), the transport only: each
keeps its own case folder. The bundle the submitter links carries the staged deck inputs as files (the cache objects
under `staged/cache/`), the receiver binds its own case folder for the run and reads only what the bundle pins, and
after the run it serves every file the run folder gained back through the same store; the submitter downloads them,
checked, into its own `runs/<run_id>/` before it appends the record and publishes. The receiving
daemon sets its own `LOCAL_CORES`, `CONTAINER_CORES` and
`SOLVE_BUDGET_S` and holds the engine images it runs.

The object store's endpoint, key pair and region are passed to the client explicitly, from the settings file first and the process second; ambient credentials are never what a write carries. A store with no endpoint stated refuses by name.
The connect token is minted at first start into the daemon's own config and verified on every connection; the socket's origin never substitutes for it.
