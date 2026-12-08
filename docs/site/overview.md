# TRID3NT Local -- Overview

**TRID3NT Local** is the QGIS product: a QGIS plugin plus a local daemon, running entirely
on one machine. The dock is the client -- there is no web UI in this repo. No AWS account, no
cloud dependency for the core loop. The LLM is pluggable: a local model served by Ollama (or
vLLM, llama.cpp, LM Studio) or any cloud OpenAI-compatible API, through one provider seam.

Repo: `trid3nt-local`, standalone and publishable: plugin, server and engine workers, with no
upstream sync.

---

!!! note "Where this section is edited"
    The canonical source for these pages is `trid3nt-local/docs/site/`.

---

## Where each concern runs

Every substrate is local and sits behind an env-gated seam, so pointing one somewhere else is
an environment value rather than a code path.

| Concern | Local substrate | Seam |
|---------|-----------------|------|
| LLM | Ollama `qwen3:8b-16k`, or any OpenAI-compatible endpoint | `MODEL_PROVIDER=openai` + `openai_adapter.py` |
| Case storage | the case folder, served over HTTP by the daemon; MinIO on `:9000` only as the `Case.link` / remote-runner transport | `CASES_ROOT`, `Case.link` |
| Persistence | FilePersistence -- JSON store on disk | `TRID3NT_DEV_PERSISTENCE_DIR` |
| Rendering | the QGIS plugin opens what the case folder holds natively - a COG through GDAL `/vsicurl` over the daemon's case-file route, a mesh staged for MDAL - and styles it client-side from the declared row | `render/` emits the `s3://` uri and the `.qml` |
| Solvers | local docker per engine | `TRID3NT_SOLVER_BACKEND`, per-engine gates |

Data fetchers need internet (USGS/NOAA/OSM/etc. are public HTTPS or anonymous public S3) but
no cloud account. "Offline" means no-cloud-ACCOUNT, not air-gapped.

---

## Architecture

```mermaid
graph TD
    subgraph Client["QGIS"]
        Dock["TRID3NT dock (plugin)"]
    end

    subgraph Agent["Agent (host venv, venvs/agent)"]
        WS["WS :8765 (chat protocol)"]
        HTTP["HTTP :8766 (tool catalog, library, cases)"]
        Tools["147 tools + tool retrieval (top-K)"]
        FP["FilePersistence\ndata/persistence/"]
    end

    subgraph LLM["LLM (pluggable)"]
        Ollama["Ollama :11434/v1\nqwen3:8b-16k (default)"]
        CloudAPI["...or any OpenAI-compatible\ncloud endpoint"]
    end

    subgraph Storage["Case folders"]
        Cases["CASES_ROOT/<case>/\ndata, runs, cache"]
    end

    subgraph Solvers["Local solvers"]
        TELEMAC["TELEMAC\ndocker trid3nt-local/telemac"]
    end

    Dock -- "ws://localhost:8765" --> WS
    Dock -- "http://localhost:8766" --> HTTP
    Dock -- "COG reads (/vsicurl /api/case-file)" --> HTTP
    HTTP --> Cases
    WS --> Tools
    Tools -- "chat/completions (streaming tools)" --> Ollama
    Tools -.-> CloudAPI
    Tools --> FP
    Tools -- "COGs, meshes, completion.json" --> Cases
    Tools --> TELEMAC
    Solvers -- "outputs" --> Cases
```

The flow: prompt -> LLM tool selection -> fetch/compute tools ->
solver dispatch -> the run's outputs under the case's `runs/` -> `render/` emits the `s3://` uri in the
format QGIS opens it in - a COG, a GeoJSON, the solver's own mesh with the dataset files written
beside it - and the plugin loads it and applies the envelope's legend/style client-side.
One folder, one scheme: a layer is the file of the case folder its `s3://<data|runs|cache>/<key>` names, read
through the daemon's case-file route - so a remote client is a base URL, not a code path.
Only the substrate under each seam changes.

---

## Section map

| Page | Contents |
|------|----------|
| [Install](install.md) | From-scratch setup: binaries, venvs, docker images, MinIO (optional), Ollama, start scripts, ports |
| [Configuration](configuration.md) | The full `.env.local` reference -- every variable, default, and why it matters |
| [Models](models.md) | Local model matrix, tool retrieval top-K, routing benchmark results |
| [Engines](engines.md) | Per-engine local execution matrix (binary / docker / subprocess) + runtimes |
| [Troubleshooting](troubleshooting.md) | The greatest hits: symptoms, root causes, fixes |
