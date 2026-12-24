# TRID3NT Local -- Install

There are three install paths, depending on what this machine is for. Pick one:

| Path | This machine is... | What you do | QGIS needed here? |
|------|---------------------|--------------|--------------------|
| [Client-only](#client-only-install) | a laptop that just wants the chat dock | copy one `.zip`, install from ZIP | Yes |
| [Daemon-only](#daemon-only-install-from-scratch) | a PC / headless box running the server | full from-scratch setup below | No -- `plugin/` is never loaded |
| [Both](#both-one-dev-machine) | one dev machine doing everything | daemon-only steps + `make plugin` | Yes |

Everything the daemon-only / both paths install lands inside the repo directory
(`bin/`, `third_party/`, `venvs/`, `data/`, `logs/`, `run/` are gitignored), except the person's own settings and
access token in `~/.trid3nt/` (`TRID3NT_HOME`); nothing is installed system-wide except Docker and (optionally)
Ollama.

---

## Client-only install

The client machine needs **no git clone, no Python venv, no server** -- just QGIS
and one file.

**Prerequisites**

| Requirement | Why |
|-------------|-----|
| QGIS 3.28 or later | plugin's `qgisMinimumVersion` (`plugin/metadata.txt`) |

**Steps**

1. On *any* checkout of this repo (the daemon machine, or a throwaway clone),
   from the repo root:

   ```sh
   make plugin-zip
   ```

   Writes `dist/trid3nt-plugin-<version>.zip` (the version is `plugin/metadata.txt`'s); it needs `make`, `rsync`
   and `zip` on that machine.
2. Copy that one file to the client machine (scp, USB, a tailnet file share --
   anything; the client never touches git).
3. In QGIS: **Plugins > Manage and Install Plugins > Install from ZIP**, point it
   at the file.
4. Enable **TRID3NT** in the Plugin Manager (check "Show also Experimental
   Plugins" under Settings -- the plugin ships `experimental=True`).
5. Open the dock (toolbar trident icon) > **Settings**, and set:
   - **Server URL** -- `ws://127.0.0.1:8765/ws` if the daemon runs on this same
     machine, or the daemon's tailnet address for a remote daemon, e.g.
     `ws://100.x.x.x:8765/ws`.
   - **Server token** -- required. The daemon printed it at first start and
     keeps it in `~/.trid3nt/access_token`; paste that value here.

   See [Remote daemon access (tailnet)](configuration.md#remote-daemon-access-tailnet)
   for how the plugin learns the HTTP endpoint from that one URL.

**Updates.** The in-dock Update button is gone -- the daemon now serves a real
QGIS custom plugin repository, so QGIS's own Plugin Manager handles it: **Plugin
Manager > Settings > Plugin Repositories > Add...**, name it anything, URL
`http://<daemon-host>:8766/plugins/plugins.xml` (`http://127.0.0.1:8766/...` for a
local daemon, the tailnet address for a remote one), and leave "Check for
updates on startup" on. Plugin Manager then diffs the served version against
what's installed and offers Upgrade like any other repository -- no zip, no
`make plugin-zip`, on every client including a Mac over tailnet.

Full plugin walkthrough (dev install, test suite): [plugin/README.md](../../plugin/README.md).

---

## Plugin dependencies: matplotlib, per OS

QGIS bundles its own Python, and that bundle already carries most of what
this plugin needs -- QGIS 4.0.3, for example, ships numpy, pandas, shapely,
pyproj, lxml and psycopg2, none of which this plugin has to install. The one
gap: **matplotlib**, which QGIS 3 bundled and QGIS 4 dropped -- the Charts
dock needs it and nothing else does.

`install_dependencies.py` (pure stdlib, ships inside the plugin) is
the general fix on Linux/Windows: it checks every third-party import the
plugin actually makes (today, just matplotlib), reports a present/missing
table, installs only what's missing into the running interpreter,
re-verifies, and exits nonzero if anything is still missing. **On macOS it
prints the wheel-download recipe below instead** -- there is no interpreter
there for it to install into (see why below).

**Linux** -- QGIS runs under the system python3, which already has pip:

```bash
python3 -m pip install matplotlib
# or: python3 trid3nt_qgis/install_dependencies.py
```

**Windows** -- the OSGeo4W python.exe QGIS ships with also has pip
(adjust to your install path):

```bash
"C:\Program Files\QGIS 3.xx\apps\Python3xx\python.exe" -m pip install matplotlib
```

**macOS** -- QGIS 4's bundled Python has **no pip module at all**
("No module named pip") -- not a PATH problem, not a
missing package, pip is simply absent from that interpreter, so nothing can
be installed into it, by any method. The fix: use your
**system python3** as a pure wheel downloader, then unzip the wheels
straight into the QGIS profile's own `python/` dir, which is already on
QGIS's `sys.path` -- no QGIS-side interpreter involved at all:

```bash
python3 -m pip download matplotlib --only-binary=:all: \
  --python-version <3.NN from this QGIS's Python> \
  --platform <macosx_11_0_arm64 or macosx_11_0_x86_64> \
  --implementation cp -d /tmp/qgis_mpl
rm -f /tmp/qgis_mpl/numpy*.whl
for w in /tmp/qgis_mpl/*.whl; do unzip -o -q "$w" -d "<profile>/python"; done
```

The `rm` line matters: QGIS bundles its own numpy, and unpacking the
downloaded numpy wheel into the profile shadows it and breaks shapely
(and with it all of PyQGIS) at startup. If that happens, recover with
`rm -rf "<profile>/python"/numpy*` and restart QGIS.

`<3.NN>` is this QGIS's own `sys.version_info`, `<arm64|x86_64>` is
`platform.machine()`, and `<profile>/python` is two directories up from
where the plugin itself lives (`<profile>/python/plugins/trid3nt_qgis/`). For
an existing default Linux profile, run `scripts/install_plugin.sh` once to copy
the saved settings and enabled state and remove the old package. Restart QGIS
to load the installed copy. The
Charts dock's "Missing matplotlib" panel shows this exact two-line block
with every value already filled in for the QGIS you're running (Copy
button) -- it never runs either recipe for you, on any OS: run the command
yourself in a real terminal, then restart QGIS.

## Daemon-only install (from-scratch)

Follow this on the machine that will actually run the server (`trid3nt_server`
with `trid3nt` and `trid3nt_harness`, + the solvers). If this machine will ALSO run QGIS, this is still the
right starting point -- see [Both](#both-one-dev-machine) for the one extra step.

### Prerequisites

| Requirement | Why |
|-------------|-----|
| Linux x86_64 | binaries (mf6, triangle, gridgen) and docker images are linux-amd64 |
| git, make, curl, unzip, python3 | the clone and the `make` targets; `fetch_binaries.sh` unzips with `unzip` and `python3` |
| Python 3.12 | agent venv (`uv` fetches it when the system has none) |
| [uv](https://astral.sh/uv) | venv + dependency management (`make venv` takes `uv` from `PATH`, else `~/.local/bin/uv`) |
| Docker | every solver runs in a container built from `workers/` |
| An LLM endpoint | [Ollama](https://ollama.com) locally, or any OpenAI-compatible endpoint, or Anthropic |
| rsync, zip | only for `make plugin-zip` and `make plugin` |

!!! warning "Docker group"
    Your user must be in the `docker` group. If you were **just** added, the running shell has
    not picked up the group -- either log out/in or wrap every docker-touching command
    (including the agent start) in `sg docker -c '...'`. See
    [Troubleshooting](troubleshooting.md#docker-permission-denied).

### 1. Clone and set up

```sh
git clone <this repo> trid3nt-local && cd trid3nt-local
make setup
```

`make setup` runs three targets, each safe to run again:

- `make env` writes a starter `.env.local` (never over an existing one): the endpoint key
  (`TRID3NT_OPENAI_API_KEY=not-needed`, right for a local Ollama) and the local persistence path.
- `make binaries` installs, sha256- and version-checked, **MODFLOW 6.7.0** `bin/mf6` and **triangle** and
  **gridgen** (MODFLOW-ORG executables release 29.0) `bin/triangle`, `bin/gridgen`.
- `make venv` builds `venvs/agent` and installs `contracts/` and the server package editable, with the `dev`
  extra the suite runs under. `wheels/` carries the PyPI-absent wheels it installs via `--find-links`
  (`pfdf`, read as a DATA library by `usgs.statsgo` and the non-default 3DEP resolutions); do not delete it.

### 2. Name the model

The provider, endpoint and model are settings, never `.env.local` variables, and the daemon refuses to start
without a model. Write them before the first start:

```sh
venvs/agent/bin/trid3nt settings MODEL_BASE_URL http://localhost:11434/v1   # Ollama; or the cloud endpoint
venvs/agent/bin/trid3nt settings MODEL qwen3:8b-16k                         # the model that endpoint serves
```

They land in `~/.trid3nt/settings.json` (`$TRID3NT_HOME/settings.json` when set); `MODEL_PROVIDER` is `openai`
by default. A cloud endpoint's key goes in `.env.local` as `TRID3NT_OPENAI_API_KEY` -- create the account and the key
with the provider yourself. `scripts/use_openrouter.sh <KEY> [model]` writes both for OpenRouter. Once the daemon runs,
the dock's Settings switch the model live. Every variable and setting: [Configuration](configuration.md).

### 3. Ollama + the default model (local LLM only)

Install Ollama, then pull the base model and create the 16k-context variant named above:

```sh
ollama pull qwen3:8b
printf 'FROM qwen3:8b\nPARAMETER num_ctx 16384\n' > /tmp/Modelfile.qwen3-16k
ollama create qwen3:8b-16k -f /tmp/Modelfile.qwen3-16k
```

- Ollama's default `num_ctx` (4096) is too small for the system prompt + tool schemas + case
  context; 16384 fits. See [Models](models.md).
- A Qwen3-family model answers in its reasoning channel, so turns render no text, unless the system prompt ends
  with `/no_think`: uncomment `TRID3NT_OPENAI_EXTRA_SYSTEM=/no_think` in `.env.local`. See
  [Troubleshooting](troubleshooting.md#qwen3-thinking-mode-swallows-all-output).

### 4. Start and check

```sh
sg docker -c 'make up'    # agent (WS :8765, HTTP :8766), inside the docker group
make status               # agent (8766) / ollama (11434) health, and minio (9000) where it runs
make test                 # the six suite slices, zero failures
make stop
```

Where the system `python3` imports PyQGIS, the plugin's Qt tests run under it and import `websockets` there:
`sudo apt install python3-websockets` (or `python3 -m pip install --user websockets` where pip may write). Without
PyQGIS those tests skip.

The start script prints the access token path (`~/.trid3nt/access_token`, minted at first start); the plugin
presents it. The daemon points docker at the `DOCKER_HOST` setting, else the rootless docker socket, since that
is the engine holding the locally built worker images -- state the setting
(`unix:///var/run/docker.sock`) for a rootful daemon. The start script is stop-then-start (kills a prior instance via
its pidfile), writes `run/agent.pid` and logs to `logs/agent.log`; a crash before logging starts lands in
`logs/agent_boot.log`. The ports are the `AGENT_PORT` setting and `TRID3NT_AGENT_HTTP_PORT`; `make status` checks the
defaults. The headless QGIS session `make up` also starts is a dev tool (`dev/testing/headless_qgis.py`); a clone
carries none, so `make up` skips it, and a source that borrows a QGIS layer answers once the plugin connects.

### 5. What each engine needs

A run reaches an engine only when its pieces are on this machine; nothing below is fetched at run time.

- **Worker images**: each engine's image is built locally from its `workers/` Dockerfile, one-time and cached; the
  build commands are in [workers/README.md](../../workers/README.md). TELEMAC:
  `sg docker -c 'bash scripts/build_telemac_image.sh'`.
- **TELEMAC steering tree** (opentelemac v9.0.0 scripts and keyword dictionaries; about 1.2 GB downloaded once,
  8 MB kept): `bash scripts/fetch_opentelemac.sh` -> `third_party/opentelemac`, sha256-pinned.
- **Vertical-datum grids** (GEOID18, GEOID12B, VERTCON 2, EGM2008; about 110 MB): `bash scripts/fetch_proj_grids.sh`
  -> `third_party/proj` (`TRID3NT_PROJ_GRIDS` overrides), sha256-pinned.
- **The OceanMesh2D mesher** is the `mesh` extra; it builds C++ extensions against CGAL:

  ```sh
  sudo apt install libcgal-dev libgmp-dev libmpfr-dev libeigen3-dev
  uv pip install --python venvs/agent/bin/python -e '.[mesh]'
  ```

### 6. MinIO (optional)

A daemon run reads and writes its case folder; nothing in the core loop needs an object store. MinIO is only the
transport behind `Case.link` and a remote runner, so skip this step unless you use one of those.

```sh
make minio
```

It fetches `bin/minio` and `bin/mc` when absent, starts the server on `:9000` (console `:9001`, user `trid3nt`) with
data under `data/minio/`, and creates the buckets `trid3nt-runs` and `trid3nt-cache`. dl.min.io no longer serves the
community builds, so the fetch can refuse: place a `minio` and an `mc` binary at `bin/minio` and `bin/mc` yourself and
run `make minio` again. It prints the four lines to add to `.env.local` (`AWS_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`,
`AWS_SECRET_ACCESS_KEY`, `AWS_REGION`); `make env` does not write them, because nothing else reads them.
`make up MINIO=1` runs `make minio` before the agent.

---

## Both (one dev machine)

Run every step under [Daemon-only install](#daemon-only-install-from-scratch)
above, then also install the plugin into your QGIS profile:

```sh
make plugin
```

This runs `scripts/install_plugin.sh`, which `rsync -a --delete`s
`plugin/` into `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/trid3nt_qgis/`
-- QGIS loads that installed profile COPY, never the repo checkout directly, so
a plugin-side code change needs `make plugin` again to reach QGIS. After
syncing, reload in QGIS: **Plugins > Plugin Reloader** (or restart QGIS), then
enable **TRID3NT** in the Plugin Manager if it is not already.

---

## Ports

| Port | Service | Notes |
|------|---------|-------|
| 8765 | Agent WebSocket | chat protocol (`TRID3NT_AGENT_PORT`) |
| 8766 | Agent HTTP | tool catalog, library, cases, layers, QGIS plugin repository (`TRID3NT_AGENT_HTTP_PORT`) |
| 9000 | MinIO S3 API (optional) | `AWS_ENDPOINT_URL` target, only for `Case.link` and a remote runner; console on 9001 |
| 11434 | Ollama | OpenAI-compatible endpoint at `/v1` |

## Data directories (gitignored)

- `bin/` -- downloaded binaries (mf6, triangle, gridgen; minio and mc where `make minio` ran)
- `third_party/` -- the opentelemac tree, the PROJ grids and the downloaded archives
- `venvs/` -- Python virtual environments (agent)
- `data/minio/` -- MinIO object storage (only where `make minio` ran)
- `data/persistence/` -- agent FilePersistence store (cases, layers)
- `data/runs/` -- solver rundirs mounted into containers (`TRID3NT_RUNS_DIR`)
- `logs/`, `run/` -- service logs and PID files
- `run/plugin-repo-cache/` -- the built `trid3nt.zip` served at `/plugins/trid3nt.zip`, cached until the daemon's git HEAD moves (`TRID3NT_PLUGIN_REPO_CACHE_DIR`)

## Troubleshooting

Something not working? [Troubleshooting](troubleshooting.md) covers the greatest
hits: Docker group permissions, the Qwen3 thinking-mode empty-reply symptom,
MinIO hijacking public NOAA buckets, a cold tool-retrieval index right after
startup, and more.
