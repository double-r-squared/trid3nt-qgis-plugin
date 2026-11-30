# Makefile -- TRID3NT Local runtime targets
REPO_ROOT := $(shell pwd)
SCRIPTS   := $(REPO_ROOT)/scripts
DEV       := $(REPO_ROOT)/dev
RUN_DIR   := $(REPO_ROOT)/run
LOG_DIR   := $(REPO_ROOT)/logs

.PHONY: binaries minio agent venv status stop setup up down plugin env help plugin-zip plugin-repo reap
.PHONY: test test-fetchers test-spatial test-engines test-server test-model-surface test-packages test-changed lint

# ---- orchestration (the clone -> run flow) ----------------------------------
help:
	@echo "TRID3NT Local -- bundled local server + QGIS plugin"
	@echo ""
	@echo "  make setup    one-time: create .env.local, fetch binaries, build the agent venv"
	@echo "  make env       write a starter .env.local (edit it: set your LLM key)"
	@echo "  make up        start the local stack (minio + agent)"
	@echo "  make plugin    install the QGIS plugin into your QGIS profile (then reload it)"
	@echo "  make status    health-check the running services"
	@echo "  make down      stop everything"
	@echo "  make test      the six suite slices, zero failures"
	@echo "  make test-changed  only the slices the change since SINCE (default HEAD) can reach, plus packages"
	@echo "  make lint      the prose guards in dev/ (skipped when dev/ is absent)"

# ---- suite -------------------------------------------------------------
# Six slices by subsystem, run from the repo root. Globs are unquoted so the
# shell expands them; TRID3NT_CACHE_BUCKET is unset so no test can reach a live
# cache bucket; cacheprovider is off so a slice leaves nothing behind.
PYTEST = env -u TRID3NT_CACHE_BUCKET venvs/agent/bin/python -m pytest \
         -p no:cacheprovider --timeout=300 -q

test-fetchers:      ; $(PYTEST) tests/fetchers
test-spatial:       ; $(PYTEST) tests/derive tests/render tests/mesh
test-engines:       ; $(PYTEST) tests/telemac tests/runtime tests/solver tests/search tests/sdk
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

# One-time bootstrap: env template + binaries (minio/mf6/...) + the agent venv.
setup: env binaries venv
	@echo "setup done. Edit .env.local (LLM endpoint + key), then: make up"

# Create .env.local from the template on first run (never clobber an existing one).
env:
	@if [ -f $(REPO_ROOT)/.env.local ]; then echo ".env.local exists - not clobbering"; else \
	printf '%s\n' \
	  '# TRID3NT local env - fill in your LLM endpoint + key' \
	  'MODEL_PROVIDER=openai' \
	  'TRID3NT_OPENAI_BASE_URL=https://openrouter.ai/api/v1' \
	  'TRID3NT_OPENAI_MODEL=anthropic/claude-3.5-haiku' \
	  'TRID3NT_OPENAI_API_KEY=sk-or-v1-REPLACE-ME' \
	  'AWS_ENDPOINT_URL=http://127.0.0.1:9000' \
	  'AWS_ACCESS_KEY_ID=minioadmin' \
	  'AWS_SECRET_ACCESS_KEY=minioadmin' \
	  'AWS_DEFAULT_REGION=us-east-1' \
	  'TRID3NT_CACHE_BUCKET=trid3nt-cache' \
	  'TRID3NT_DEV_PERSISTENCE_DIR=$(REPO_ROOT)/data/persistence' \
	  > $(REPO_ROOT)/.env.local; \
	echo "wrote .env.local - edit it and set your API key"; fi

# Start the backend stack the plugin talks to (minio must precede the agent).
up: minio agent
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
	@bash $(SCRIPTS)/start_minio.sh
	@bash $(SCRIPTS)/init_minio.sh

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
	@~/.local/bin/uv venv --python 3.12 $(REPO_ROOT)/venvs/agent
	@~/.local/bin/uv pip install --python $(REPO_ROOT)/venvs/agent/bin/python \
	  --find-links $(REPO_ROOT)/wheels \
	  -e $(REPO_ROOT)/contracts \
	  -e $(REPO_ROOT)

status:
	@echo "=== TRID3NT Local service status ==="
	@printf "minio  (9000): " && \
	  if curl -sf http://127.0.0.1:9000/minio/health/live > /dev/null 2>&1; \
	  then echo "OK"; else echo "FAIL"; fi
	@printf "agent  (8766): " && \
	  if curl -sf http://127.0.0.1:8766/api/case-list > /dev/null 2>&1; \
	  then echo "OK"; else echo "FAIL"; fi
	@printf "ollama (11434): " && \
	  if curl -sf http://127.0.0.1:11434/api/tags > /dev/null 2>&1; \
	  then echo "OK (optional local LLM)"; else echo "not running (optional)"; fi

# Object-store retention: what no live Case pins and what is past its TTL class
# window goes. The daemon runs no periodic task, so retention happens when this
# is typed; it reads the same .env.local the stack runs on.
reap:
	@set -a; . $(REPO_ROOT)/.env.local; set +a; \
	  $(REPO_ROOT)/venvs/agent/bin/python -c "import asyncio; \
	  from trid3nt.store.sweep import reap; \
	  print(len(asyncio.run(reap())), 'spent cache objects deleted')"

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
