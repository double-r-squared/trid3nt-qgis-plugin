# `scripts/` - what you type

Entry points that SHIP: they start, stop, install and build the local stack,
plus the checker and the dictionary extractor the suite runs. What measures, renders, drives or stages is
a dev tool and lives under `dev/`, which git does not carry.

## Files

| file | what it is |
| --- | --- |
| `fetch_proj_grids.sh` | Install the sha256-pinned PROJ vertical grids the offline datum seam reads into `third_party/proj` (`TRID3NT_PROJ_GRIDS`). |
| `build_telemac_image.sh` | Build the local TELEMAC worker image. |
| `extract_telemac_dictionary.py` | Regenerate the committed TELEMAC and MASCARET keyword dictionaries from the pinned opentelemac tree installed by `scripts/fetch_opentelemac.sh`. |
| `extract_modflow_dictionary.py` | Regenerate the committed MODFLOW body dictionaries from the mf6 definition files at the release the worker carries. |
| `extract_epanet_dictionary.py` | Regenerate the committed EPANET keyword dictionary from the EPANET 2.2.0 User Manual's Appendix C.2 at the release the worker carries. |
| `extract_openquake_dictionary.py` | Regenerate the committed OpenQuake job.ini dictionary from the engine's own `OqParam` validation class and its documentation, read inside the pinned worker image. |
| `extract_pelicun_dictionary.py` | Regenerate the Pelicun assessment configuration and Hazus flood loss IDs from the pinned Pelicun and SimCenter DLML wheels. |
| `extract_swmm_dictionary.py` | Regenerate the committed SWMM option dictionary from the EPA SWMM 5.2.4 solver's own C source (its keyword tables, option reader and defaults) at the release the worker carries. |
| `extract_geoclaw_dictionary.py` | Regenerate the committed GeoClaw module dictionaries (`geoclaw` and `geoclaw_bouss`) from Clawpack's own Data classes (run with the spike venv interpreter; clawpack never enters `venvs/agent`). |
| `extract_pestpp_dictionary.py` | Regenerate the committed PEST++ option dictionary from the 5.2.27 users manual at the release tag (`--manual` for a local copy, held to the tag's blob) read against the binary's own parse-only records in `tests/fixtures/pestpp/defaults` and its `da` and `mou` subdirectories (`--tool-names <tool>` prints the names study of one tool). |
| `generate_us_state_envelopes.py` | Regenerate the committed US state envelope table (`trid3nt/sources/us_state_envelopes.py`) and the conterminous land envelope from the Census cartographic boundary file. |
| `fetch_binaries.sh` | Idempotent, checksum- and version-checked downloader for `mf6`, `triangle` and `gridgen`; with `minio` (run by `make minio`), also `minio` and `mc`. |
| `fetch_opentelemac.sh` | Install the sha256-pinned opentelemac v9.0.0 steering tree into `third_party/opentelemac`. |
| `init_minio.sh` | Create the runs and cache buckets in the local MinIO; run by `make minio` and `make up MINIO=1` only. |
| `install_plugin.sh` | THE plugin deploy step: sync the plugin into the live QGIS profile. |
| `stac_draft_record.py` | Draft a source row from a STAC collection: what the collection states is filled verbatim, every other field is an open hole a person completes before the row loads; the publisher id is required. |
| `check_row_keys.py` | Refuse a source row that takes a key without declaring one, reading what the provider's own published description states; run when a row is added. |
| `check_records.py` | Emit and verify publisher descriptions for ArcGIS source records. |
| `test_changed.py` | Select the suite slices a change since a ref can reach (import graph, foundation and infrastructure rules, fail-safe on an unclassified path), print why, and run them; `make test-changed [SINCE=ref]`. |
| `start_agent.sh` | Start the daemon for local dev, loading `.env.local`. |
| `start_headless_qgis.sh` | Start the daemon's headless QGIS session beside it (`make agent`); skips when the HEADLESS_QGIS setting is off, PyQGIS is absent or the dev session script is not on this checkout. |
| `start_minio.sh` | Start MinIO, writing its pid and log under `run/` and `logs/`. |
| `use_openrouter.sh` | Point the daemon at OpenRouter, or back at a local Ollama: the endpoint and model as settings, the key in `.env.local`. |
