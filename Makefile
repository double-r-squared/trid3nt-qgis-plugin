# Makefile -- TRID3NT Local runtime targets
REPO_ROOT := $(shell pwd)
SCRIPTS   := $(REPO_ROOT)/scripts
DEV       := $(REPO_ROOT)/dev
RUN_DIR   := $(REPO_ROOT)/run
LOG_DIR   := $(REPO_ROOT)/logs
# uv on PATH, else the path its installer writes.
UV        ?= $(or $(shell command -v uv 2>/dev/null),$(HOME)/.local/bin/uv)

.PHONY: binaries minio agent venv status stop setup up down plugin env help plugin-zip plugin-repo
.PHONY: test test-fetchers test-spatial test-engines test-server test-model-surface test-packages test-changed lint

# ---- orchestration (the clone -> run flow) ----------------------------------
help:
	@echo "TRID3NT Local -- bundled local server + QGIS plugin"
	@echo ""
	@echo "  make setup    one-time: create .env.local, fetch binaries, build the agent venv"
	@echo "  make env       write a starter .env.local (edit it: set your LLM key)"
	@echo "  make up        start the local stack (the agent; MINIO=1 also starts MinIO)"
	@echo "  make minio     start MinIO and create its buckets (only for Case.link and a remote runner)"
	@echo "  make plugin    install the QGIS plugin into your QGIS profile (then reload it)"
	@echo "  make status    health-check the running services"
	@echo "  make down      stop everything"
	@echo "  make test      the six suite slices, zero failures"
	@echo "  make test-changed  only the slices the change since SINCE (default HEAD) can reach, plus packages"
	@echo "  make lint      the prose guards in dev/ (skipped when dev/ is absent)"

# ---- suite -------------------------------------------------------------
# Six slices by subsystem, run from the repo root. Globs are unquoted so the
# shell expands them; cacheprovider is off so a slice leaves nothing behind.
PYTEST = venvs/agent/bin/python -m pytest \
         -p no:cacheprovider --timeout=300 -q

test-fetchers:      ; $(PYTEST) tests/fetchers
test-spatial:       ; $(PYTEST) tests/derive tests/render tests/mesh
test-engines:       ; $(PYTEST) tests/telemac tests/runtime tests/solver tests/search tests/sdk tests/cli
test-server:        ; $(PYTEST) tests/server tests/inputs tests/gates tests/credentials tests/scripts
test-model-surface: ; $(PYTEST) tests/adapters tests/tools
test-packages:      ; $(PYTEST) tests/contracts tests/plugin

# The slices a change can reach (since SINCE, default HEAD), plus test-packages; scripts/test_changed.py prints why.
test-changed:       ; venvs/agent/bin/python scripts/test_changed.py --since $(or $(SINCE),HEAD)

test: test-fetchers test-spatial test-engines test-server test-model-surface test-packages

# Lint is not tests: the prose guards read the tree rather than the product's
# behaviour, so they live with the other dev tools and skip on a clone that has
# none. An underscore-led module there is a helper, not a lint.
lint:
	@if [ ! -d $(DEV)/lint ]; then \
	  echo "lint skipped: dev/ is absent - the dev tools are not on the remote"; \
	else \
	  status=0; \
	  for l in $(DEV)/lint/[!_]*.py; do \
	    venvs/agent/bin/python $$l || status=1; \
	  done; \
	  exit $$status; \
	fi

# One-time bootstrap: env template + binaries (mf6/triangle/gridgen) + the agent venv.
setup: env binaries venv
	@echo "setup done. Name the model the daemon asks for (it refuses to start without one):"
	@echo "  venvs/agent/bin/trid3nt settings MODEL_BASE_URL http://localhost:11434/v1"
	@echo "  venvs/agent/bin/trid3nt settings MODEL <model>"
	@echo "set the endpoint's key in .env.local, then: make up"

# Create .env.local from the template on first run (never clobber an existing one). The provider, endpoint and model
# are settings (trid3nt settings), never variables; the file holds the key and the local paths.
env:
	@if [ -f $(REPO_ROOT)/.env.local ]; then echo ".env.local exists - not clobbering"; else \
	printf '%s\n' \
	  '# TRID3NT local env - the LLM key and the local paths.' \
	  '# The endpoint and model are settings: venvs/agent/bin/trid3nt settings MODEL_BASE_URL <url>; ... MODEL <name>' \
	  '# not-needed for a local Ollama; a cloud endpoint takes its real key.' \
	  'TRID3NT_OPENAI_API_KEY=not-needed' \
	  '# Qwen3-family models answer in the reasoning channel unless the prompt ends with /no_think.' \
	  '# TRID3NT_OPENAI_EXTRA_SYSTEM=/no_think' \
	  'TRID3NT_DEV_PERSISTENCE_DIR=$(REPO_ROOT)/data/persistence' \
	  > $(REPO_ROOT)/.env.local; \
	echo "wrote .env.local - set the endpoint key there if it needs one"; fi

# Start the backend stack the plugin talks to. MinIO is the Case.link / remote-runner transport and nothing else:
# `make up MINIO=1` starts it (and creates its buckets) before the agent; a plain `make up` starts the agent alone.
up: $(if $(MINIO),minio) agent
	@echo "stack up. Install the plugin (make plugin) + reload QGIS."

down: stop

# Client-only artifact: a ZIP installable via QGIS > Plugins > Install from ZIP
# on any machine (no git, no server). LICENSE is copied INSIDE the plugin
# folder (plugins.qgis.org zip rule). Excludes caches/hidden files.
plugin-zip:
	@rm -rf $(REPO_ROOT)/dist/pluginzip && mkdir -p $(REPO_ROOT)/dist/pluginzip
	@rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.*' \
	  --exclude '/docs' --exclude '/Makefile' \
	  --exclude '/README.md' --exclude '/LICENSE' --exclude '/dist' \
	  $(REPO_ROOT)/plugin/ $(REPO_ROOT)/dist/pluginzip/trid3nt_qgis/
	@cp $(REPO_ROOT)/plugin/LICENSE $(REPO_ROOT)/dist/pluginzip/trid3nt_qgis/LICENSE
	@V=$$(grep '^version=' $(REPO_ROOT)/plugin/metadata.txt | cut -d= -f2); \
	cd $(REPO_ROOT)/dist/pluginzip && zip -qr ../trid3nt-plugin-$$V.zip trid3nt_qgis && \
	echo "wrote dist/trid3nt-plugin-$$V.zip (install via QGIS > Plugins > Install from ZIP, then set the Server URL)"
	@rm -rf $(REPO_ROOT)/dist/pluginzip

plugin:
	@bash $(SCRIPTS)/install_plugin.sh

binaries:
	@bash $(SCRIPTS)/fetch_binaries.sh

minio:
	@mkdir -p $(LOG_DIR) $(RUN_DIR)
	@bash $(SCRIPTS)/fetch_binaries.sh minio
	@bash $(SCRIPTS)/start_minio.sh
	@bash $(SCRIPTS)/init_minio.sh
	@echo "MinIO is up. To use it (Case.link, a remote runner) add to .env.local:"
	@echo "  AWS_ENDPOINT_URL=http://127.0.0.1:9000  AWS_ACCESS_KEY_ID=trid3nt  AWS_SECRET_ACCESS_KEY=trid3nt-local-dev  AWS_REGION=us-east-1"

# Package the plugin as a QGIS custom repository (versioned zip + plugins.xml +
# manifest under run/plugin-repo/) with the dev copy; the version stays
# metadata.txt-driven (warns, never auto-bumps, on an unbumped code change).
plugin-repo:
	@if [ ! -f $(DEV)/plugin_repo.py ]; then \
	  echo "plugin-repo skipped: dev/ is absent - the dev tools are not on the remote"; \
	else \
	  venvs/agent/bin/python $(DEV)/plugin_repo.py; \
	fi

agent:
	@mkdir -p $(LOG_DIR) $(RUN_DIR)
	@bash $(SCRIPTS)/start_agent.sh
	@bash $(SCRIPTS)/start_headless_qgis.sh

venv:
	@$(UV) venv --allow-existing --python 3.12 $(REPO_ROOT)/venvs/agent
	@$(UV) pip install --python $(REPO_ROOT)/venvs/agent/bin/python \
	  --find-links $(REPO_ROOT)/wheels \
	  -e $(REPO_ROOT)/contracts \
	  -e "$(REPO_ROOT)[dev]"

status:
	@echo "=== TRID3NT Local service status ==="
	@printf "minio  (9000): " && \
	  if curl -sf http://127.0.0.1:9000/minio/health/live > /dev/null 2>&1; \
	  then echo "OK (optional Case.link / remote-runner store)"; else echo "not running (optional)"; fi
	@printf "agent  (8766): " && \
	  if curl -sf http://127.0.0.1:8766/api/case-list > /dev/null 2>&1; \
	  then echo "OK"; else echo "FAIL"; fi
	@printf "ollama (11434): " && \
	  if curl -sf http://127.0.0.1:11434/api/tags > /dev/null 2>&1; \
	  then echo "OK (optional local LLM)"; else echo "not running (optional)"; fi

stop:
	@echo "=== stopping TRID3NT Local services ==="
	@if [ -f $(RUN_DIR)/minio.pid ]; then \
	  PID=$$(cat $(RUN_DIR)/minio.pid); \
	  if kill -0 $$PID 2>/dev/null; then \
	    echo "stopping minio (pid $$PID)"; kill $$PID; \
	  else echo "minio not running (stale pid $$PID)"; fi; \
	  rm -f $(RUN_DIR)/minio.pid; \
	else echo "no minio.pid found"; fi
	@if [ -f $(RUN_DIR)/agent.pid ]; then \
	  PID=$$(cat $(RUN_DIR)/agent.pid); \
	  if kill -0 $$PID 2>/dev/null; then \
	    echo "stopping agent (pid $$PID)"; kill $$PID; \
	  else echo "agent not running (stale pid $$PID)"; fi; \
	  rm -f $(RUN_DIR)/agent.pid; \
	else echo "no agent.pid found"; fi
	@if [ -f $(RUN_DIR)/headless_qgis.pid ]; then \
	  PID=$$(cat $(RUN_DIR)/headless_qgis.pid); \
	  if kill -0 $$PID 2>/dev/null; then \
	    echo "stopping headless qgis (pid $$PID)"; kill $$PID; \
	  else echo "headless qgis not running (stale pid $$PID)"; fi; \
	  rm -f $(RUN_DIR)/headless_qgis.pid; \
	else echo "no headless_qgis.pid found"; fi
	@echo "done"
