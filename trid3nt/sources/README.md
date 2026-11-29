# `sources/` - the registry of sources

Every source the system fetches from is a declared row the router executes: one folder per source in a phenomenon group,
named by the tree walk (`declared.py`) and registered when first read. A fetcher produces data from outside; its body is the row, never a function
of its own. The cache shim and the router are the two seams every source passes through.

## Files

| file | what it is |
| --- | --- |
| `declared.py` | The source rows by name, read off the tree without parsing a row or importing a fetcher. |
| `_fetch_common.py` | The typed fetch errors and bbox helpers every fetcher shares. |
| `_public_s3.py` | Anonymous access to public AWS S3 buckets, independent of the caller's credentials. |
| `_proj_grids.py` | The offline vertical seam: NGVD29, NAVD88 and EGM2008 heights converted per point on PROJ grids `scripts/fetch_proj_grids.sh` installs (`TRID3NT_PROJ_GRIDS`, else `third_party/proj`). |
| `us_states.py` | US state and NWS area-code resolution, shared by the alert fetchers. |
| `cache.py` | The cache shim - content-addressed read-through / write-on-miss, the sole writer of the cache bucket's `cache/` prefix, and the read of that address back to the dataset and key it names. |
| `_slab2_grids.py` | The USGS Slab2 seam: the subduction-interface depth, strike and dip grids of every zone, read at a place. |
| `_tile_mosaic.py` | Many georeferenced tiles onto one AOI grid: the shared raster-row mechanic. |
| `us_state_envelopes.py` | The envelope of every US state and territory, and of the conterminous United States; generated, never edited by hand. |
| `__init__.py` | The package door; shared cross-domain helpers live at this level, everything else under a phenomenon group. |

## Subfolders

| folder | what it is |
| --- | --- |
| `climate/` | Sources of the `climate` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `hazard/` | Sources of the `hazard` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `hydrology/` | Sources of the `hydrology` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `imagery/` | Sources of the `imagery` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `ocean/` | Sources of the `ocean` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `socioeconomic/` | Sources of the `socioeconomic` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `soil/` | Sources of the `soil` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `terrain/` | Sources of the `terrain` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `weather/` | Sources of the `weather` phenomenon group: one folder per source, its row (`source.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `_router/` | The router engine and everything it runs a row through. See below. |

## The router and its shared root

| entry | what it is |
| --- | --- |
| `_router/router.py` | The router engine: a declared row plus the ask to a request, a response and a typed layer. |
| `_router/spec.py` | The source-spec loader - schema validation, co-located corpus pickup, tree walk. |
| `_router/registration.py` | Promotion: a row becomes a registered tool with a synthesized signature and schema. |
| `_router/fetch_resolution.py` | The fetch-resolution gate's providers the router's `GateSpec` names: the card a heavy raster fetch is confirmed on, and the rung a proceed pins. |
| `_router/key_answer.py` | A provider's 401/403/498/499 answer read in one place and turned into the typed `KEY_REQUIRED` / `KEY_REJECTED` ask. |
| `_router/key_statement.py` | What a provider states machine-readably about a key: ArcGIS service document, OGC capabilities, OpenAPI security. |
| `_router/emit_on_fetch.py` | Surfacing a fetched INPUT as a `role=context` layer through the emission seam. |
| `_router/errors.py` | The router's typed-error hierarchy over the shared fetch bases. |
| `_router/executors/` | How a request is actually run: HTTP JSON, raster COG, vector FlatGeobuf, zipped vector, station timeseries, library delegates, animation frames. |
| `_router/hooks/` | The hook contract (`RequestPlan`, `register_hook`, `resolve_hook`) and the modules SEVERAL rows share; the loader walks both this folder and the co-located `hooks.py` files. |
| `<group>/<spec>/hooks.py` | One row's own `build_request` / `parse_response` overrides - what the row cannot declare, beside the row, registered by the tree walk. |
| `_router/transforms/` | Post-fetch shaping: the tiled mosaic - a bbox split over the tile size, each tile through the executor, merged first-non-nodata. |
| `_router/transport/` | The one retry authority: the pooled HTTP client, the GDAL read policy every remote raster opens under, staged-object resolution, zip-object reads, and their typed errors. |
