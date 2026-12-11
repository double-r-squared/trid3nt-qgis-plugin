# `sources/` - the registry of sources

Source rows live in phenomenon groups. The tree walk in `declared.py` names them for the source catalog, and the router
executes them. The catalog also carries the geocoder and the design-storm lookup with their own record readers.
The session's `fetch` tool resolves a source or held request through this catalog.

## Files

| file | what it is |
| --- | --- |
| `catalog.py` | The spatial coverage index and AOI fraction search. |
| `declared.py` | The source rows by name, read off the tree without parsing a row or importing a fetcher. |
| `_fetch_common.py` | The typed fetch errors and bbox helpers every fetcher shares. |
| `_public_s3.py` | Anonymous access to public AWS S3 buckets, independent of the caller's credentials. |
| `_proj_grids.py` | The offline vertical seam: NGVD29, NAVD88 and EGM2008 heights converted per point on PROJ grids `scripts/fetch_proj_grids.sh` installs (`TRID3NT_PROJ_GRIDS`, else `third_party/proj`). |
| `us_states.py` | US state and NWS area-code resolution, shared by the alert fetchers. |
| `cache.py` | The cache shim - content-addressed read-through / write-on-miss, the sole writer of the cache bucket's `cache/` prefix, and the read of that address back to the dataset and key it names. |
| `metadata.py` | The reader of a layer's metadata sidecar: what its source returned about itself, and the item behind a point. |
| `_slab2_grids.py` | The USGS Slab2 seam: the subduction-interface depth, strike and dip grids of every zone, read at a place. |
| `_tile_mosaic.py` | Many georeferenced tiles onto one AOI grid: the shared raster-row mechanic. |
| `us_state_envelopes.py` | The envelope of every US state and territory, and of the conterminous United States; generated, never edited by hand. |
| `__init__.py` | The package door; shared cross-domain helpers live at this level, everything else under a phenomenon group. |

## Subfolders

| folder | what it is |
| --- | --- |
| `climate/` | Sources of the `climate` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `hazard/` | Sources of the `hazard` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `hydrology/` | Sources of the `hydrology` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `imagery/` | Sources of the `imagery` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `ocean/` | Sources of the `ocean` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `socioeconomic/` | Sources of the `socioeconomic` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `soil/` | Sources of the `soil` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `terrain/` | Sources of the `terrain` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `weather/` | Sources of the `weather` phenomenon group: one folder per source, its row (`record.yaml`), its phrasings (`corpus.yaml`) and optionally its hooks. |
| `_router/` | The router engine and everything it runs a row through. See below. |

## The router and its shared root

| entry | what it is |
| --- | --- |
| `_router/router.py` | The router engine: a declared row plus the ask to a request, a response and a typed layer, handed to the registered display (`render/display.py`) when `DISPLAY_FETCHED` is on. |
| `_router/spec.py` | The source-spec loader - schema validation, co-located corpus pickup, tree walk. |
| `_router/registration.py` | Promotion: a source row becomes an executable catalog entry with a synthesized signature and schema. |
| `_router/key_answer.py` | A provider's 401/403/498/499 answer read in one place and turned into the typed `KEY_REQUIRED` / `KEY_REJECTED` ask. |
| `_router/key_statement.py` | What a provider states machine-readably about a key: ArcGIS service document, OGC capabilities, OpenAPI security. |
| `_router/errors.py` | The router's typed-error hierarchy over the shared fetch bases. |
| `_router/executors/` | How a request is actually run: HTTP JSON, raster COG, tile mosaic, published release, vector FlatGeobuf, zipped vector, published features (items, files or an index, every field verbatim), station timeseries, library delegates, animation frames. |
| `_router/hooks/` | The hook contract (`RequestPlan`, `register_hook`, `resolve_hook`) and the modules SEVERAL rows share; the loader walks both this folder and the co-located `hooks.py` files. |
| `<group>/<spec>/hooks.py` | One row's own `build_request` / `parse_response` overrides - what the row cannot declare, beside the row, registered by the tree walk. |
| `_router/transforms/` | Post-fetch shaping: the tiled mosaic - a bbox split over the tile size, each tile through the executor, merged first-non-nodata. |
| `_router/transport/` | The one retry authority: the pooled HTTP client, the GDAL read policy every remote raster opens under, staged-object resolution, zip-object reads, and their typed errors. |

A source may declare `items` to refine its collection footprint using the
polygons its own endpoint publishes. The catalog unions intersecting items;
a collection footprint only filters places and does not measure coverage. When
the endpoint fails, coverage is undisclosed and the error is shown.
An item format is one of `arcgis`, `arcgis-image`, `stac`, `tnm`, `urllist` (a published
list of raster URLs whose filenames state each tile's corner) or `geopackage` (the newest
tile-scheme GeoPackage under a prefix, a row counting only where it states a raster URL).
A row declaring `ingest.access: tile_mosaic` reads the tiles those items link, coarsest cell
first; a tile whose header names a vertical datum other than the record's `vertical_datum`
refuses, and one that names none is the record's.
