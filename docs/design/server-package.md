# `trid3nt_server` -- the agent service (WebSocket + tool dispatch)

The Python application that serves the plugin's WebSocket protocol, hosts the
SDK's session tool registry and per-kind entry catalogs, and hosts the control plane
(`trid3nt_harness/`: the provider adapters, the turn guards and the
gates), runs the multi-turn generation loop against a **pluggable LLM
provider**, streams replies, propagates cancellation, and enforces the
determinism boundary and the confirmation-before-consequence gates.

The package's own maps are the checkable ones and this page does not restate
them: [`trid3nt_server/README.md`](../../trid3nt_server/README.md) maps the
package, and each subpackage carries its own README (the daemon core is
[`trid3nt_server/server/README.md`](../../trid3nt_server/server/README.md), the
providers are
[`trid3nt_harness/model/adapters/README.md`](../../trid3nt_harness/model/adapters/README.md)).

## The provider seam

The live default is `MODEL_PROVIDER=openai` -> `adapters/openai_adapter.py`,
which speaks the OpenAI-compatible `chat/completions` streaming API against
Ollama (default), vLLM, llama.cpp, LM Studio, OpenAI, Groq, DeepSeek, or
OpenRouter. `MODEL_PROVIDER=anthropic` selects the first-party Messages API
path; `MODEL_PROVIDER=scripted` replays a recorded cassette for zero-cost
deterministic tests. Provider selection itself lives in
`adapters/model_selection.py` and is read at call time, so no adapter import
decides it.

`trid3nt_contracts.message` is the internal history and tool-declaration
shape, and a provider adapter is the only place a provider's own nouns appear. Every adapter
yields the same streamed events, so the turn loop, the validator, the emitter
and the plugin are untouched by the provider choice. See
[Configuration](../site/configuration.md#llm-provider) for the env vars.

## Running locally

From the repo root:

```bash
make agent
# or, inside the docker group so the agent can reach the docker socket
# for the container-backed engine (recommended):
sg docker -c 'make agent'
# then in another shell:
python dev/instruments/ws_smoke.py   # WS chat smoke against the running daemon
```

`make agent` runs `scripts/start_agent.sh`, which loads `.env.local`, launches
`trid3nt_server.main` (the `trid3nt-server` console script) via the venv at
`venvs/agent/` (built by `make venv` / `make setup`), and writes a PID to `run/agent.pid`.
The daemon reads the rest as settings (settings.md): WS port `AGENT_PORT` (8765), host `AGENT_HOST`,
log file `AGENT_LOG_FILE` (default `logs/agent.log`), the docker engine `DOCKER_HOST` (default the user's rootless
socket) and the model; the HTTP port stays `TRID3NT_AGENT_HTTP_PORT` (8766). `HEADLESS_QGIS` off keeps `make agent` from starting the
windowless QGIS session. See
[Install](../site/install.md) for first-time setup and
[Configuration](../site/configuration.md) for the full `.env.local` reference.

## Scope

- The adapter round-trip (streamed `agent-message-chunk` deltas, a terminal
  `done: true` frame) against any of the providers above; the Anthropic path
  carries prompt caching through `cache_control` breakpoints.
- `cancel` interrupts in-flight generation and the in-flight solver run, and
  emits a cancelled `pipeline-state`.
- Cases are folders under the case root (`trid3nt/workspace/cases.py`); Persistence (chat / sessions / charts /
  a case's map state / users / secret refs / audit) through the
  `Persistence` seam, keyed by the case id its folder records: **file persistence only**
  (`TRID3NT_DEV_PERSISTENCE_DIR`); there is no cloud backend in this build.
- Heavy compute runs locally: TELEMAC and the mesher through locally built
  docker images -- see [Engines](../site/engines.md) for what a shipped engine
  means here. Geoprocessing and ad hoc code run in the user's QGIS session
  through the plugin. Processing links query the live provider and run the declared output.
  Explicit PyQGIS source is sent only after its exact-source approval card.
- Every wire message validated through `trid3nt_contracts` -- no hand-rolled
  JSON.

## Deploy

There is no separate deploy step for the server: edit any of the three
packages (`trid3nt/`, `trid3nt_harness/`, `trid3nt_server/`), then
restart the agent (`make agent` from the repo root; the venv installs the
package editable, so a restart picks the change up). See the root
[README's deploy seams](../../README.md#deploy-seams) for the other two seams
(the QGIS plugin, the worker images).

## Tool and entry boundaries

Every turn declares search, pick, help, run, wait and the session actions. The source, template, routine and QGIS
catalogs supply their own entry search pools. Search handles are held by the active Case across commands; pick
writes a batch of exact choices into case.py and plans once. Entry selection never adds tool declarations. `run` plans the
case.py on disk, asks the run gate once and returns the run id; `wait` returns the finished run's layers. A daemon task
(`server/session/case_watch.py`) watches the open case's case.py (mtime and sha256): an edit made outside the daemon is
planned through the session's emitter, and its fetched layers reach the map as in a turn; the daemon's own edits (a pick,
a run) never trigger it. The library endpoint includes catalog groups alongside its subsystem view.
