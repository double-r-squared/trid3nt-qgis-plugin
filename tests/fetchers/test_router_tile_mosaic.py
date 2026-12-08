"""The tile-mosaic executor: a row's declared tiles, read onto one grid.

Offline. The network edges are the item list (the catalog's item query) and the
shared mosaic; what is exercised is the decisions - which tiles a declaration
names for an AOI, what the row refuses and under which code, and what the
sea-floor mask keeps."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import box

from trid3nt.sources import catalog
from trid3nt.sources._router.errors import (
    RouterEmptyError, RouterInputError, RouterUpstreamError)
from trid3nt.sources._router.executors import tile_mosaic
from trid3nt.sources._router.registration import get_spec
from trid3nt.sources._router.router import validate_params

_RECORDED = Path(__file__).resolve().parents[1] / "fixtures" / "etopo"
_ETOPO = "ETOPO_2022_v1_15s_{}_surface.tif"


def _params(name: str, **asked):
    spec = get_spec(name)
    return spec, validate_params(spec, asked)


def _recorded_mosaic(monkeypatch, name: str):
    import rasterio

    with rasterio.open(_RECORDED / name) as src:
        grid, transform, crs = src.read(1), src.transform, src.crs
    monkeypatch.setattr(tile_mosaic, "mosaic", lambda *_a, **_kw: (grid.copy(), transform, crs, [True]))
    return grid


def test_the_etopo_grid_is_arithmetic_from_its_declared_template():
    spec = get_spec("fetch_etopo")
    urls = tile_mosaic.grid_urls(spec.ingest["tile_mosaic"]["grid"], (-85.75, 29.55, -85.25, 30.20))
    assert [u.rsplit("/", 1)[1] for u in urls] == [_ETOPO.format("N30W090"), _ETOPO.format("N45W090")]
    south = tile_mosaic.grid_urls(spec.ingest["tile_mosaic"]["grid"], (10.0, -20.0, 12.0, -18.0))
    assert [u.rsplit("/", 1)[1] for u in south] == [_ETOPO.format("S15E000")]


def test_an_etopo_ask_spanning_the_globe_refuses_rather_than_merging_it():
    spec, params = _params("fetch_etopo", bbox=[-180.0, -60.0, 180.0, 60.0])
    with pytest.raises(RouterInputError) as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == "ETOPO_INPUT_INVALID"


def test_etopo_asked_for_the_sea_floor_keeps_the_cells_below_its_zero(monkeypatch):
    """On the recorded Washington-shore answer the sea floor is the 25 cells at or below ETOPO's zero."""
    whole = _recorded_mosaic(monkeypatch, "washington_coast_bbox.tif")
    bbox = [-124.192, 47.092, -124.149, 47.16]
    spec, params = _params("fetch_etopo", bbox=bbox, surface="sea_floor")
    grid, _t, _c = tile_mosaic.read(spec, params)
    assert int(np.isfinite(grid).sum()) == 25
    assert np.array_equal(grid[np.isfinite(grid)], whole[whole <= 0.0])
    spec, params = _params("fetch_etopo", bbox=bbox)
    relief, _t, _c = tile_mosaic.read(spec, params)
    assert int(np.isfinite(relief).sum()) == 252


def test_etopo_asked_for_the_sea_floor_inland_holds_nothing(monkeypatch):
    _recorded_mosaic(monkeypatch, "etowah_bbox.tif")
    spec, params = _params("fetch_etopo", bbox=[-85.240008, 33.991712, -84.727005, 34.423822],
                           surface="sea_floor")
    with pytest.raises(RouterEmptyError, match="sea floor") as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == "ETOPO_COVERAGE_GAP"


def _stac_items(monkeypatch, items):
    """The catalog's item query answers ``items`` as (footprint, asset link) pairs, each with the raw item it came from."""
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, "_query_items", lambda spec, bounds: (
        [geometry for geometry, _ in items], [], [link for _, link in items],
        [{"id": f"item-{n}", "vendor": {"kept": [n]}} for n in range(len(items))]))


def test_stac_items_are_the_tiles_the_row_mosaics(monkeypatch):
    near = "https://x/dem/near.tif"
    _stac_items(monkeypatch, [(box(-124.2, 40.7, -124.1, 40.8), near),
                              (box(-120.0, 40.7, -119.9, 40.8), "https://x/dem/far.tif"),
                              (box(-124.2, 40.7, -124.1, 40.8), None)])
    seen = {}

    def merged(sources, target_crs, bbox, resolution_m=None, *, source=""):
        seen.update(sources=sources, resolution_m=resolution_m, target_crs=target_crs)
        return np.ones((2, 2), dtype="float32"), "T", target_crs, [True]

    monkeypatch.setattr(tile_mosaic, "mosaic", merged)
    monkeypatch.setattr(tile_mosaic, "record_item_metadata", lambda items, footprints: seen.update(
        items=items, footprints=footprints))
    spec, params = _params("fetch_regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78], resolution_m=5.0)
    grid, transform, crs = tile_mosaic.read(spec, params)
    assert seen["sources"] == [f"/vsicurl/{near}"]
    assert seen["resolution_m"] == 5.0 and crs == seen["target_crs"] == "EPSG:32610"
    # The sidecar names the item that painted, exactly as the catalog returned it, and the footprint it painted from.
    assert seen["items"] == [{"id": "item-0", "vendor": {"kept": [0]}}]
    assert [f.bounds for f in seen["footprints"]] == [(-124.2, 40.7, -124.1, 40.8)]


def test_an_aoi_no_item_reaches_refuses_as_a_coverage_gap(monkeypatch):
    _stac_items(monkeypatch, [(box(-120.0, 40.7, -119.9, 40.8), "https://x/dem/far.tif")])
    spec, params = _params("fetch_regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78])
    with pytest.raises(RouterEmptyError) as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == "REGIONAL_COASTAL_DEM_COVERAGE_GAP"


def test_an_item_list_that_cannot_be_read_refuses_rather_than_skipping(monkeypatch):
    """A fine bed silently skipped is a coarser answer nobody was told about."""
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, "_query_items", lambda spec, bounds: (_ for _ in ()).throw(OSError("no route")))
    spec, params = _params("fetch_regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78])
    with pytest.raises(RouterUpstreamError) as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == "REGIONAL_COASTAL_DEM_UPSTREAM_ERROR"


def test_more_items_than_the_ceiling_refuses_the_ask(monkeypatch):
    _stac_items(monkeypatch, [(box(-124.2, 40.7, -124.1, 40.8), f"https://x/{n}.tif") for n in range(65)])
    spec, params = _params("fetch_regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78])
    with pytest.raises(RouterInputError) as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == "REGIONAL_COASTAL_DEM_INPUT_INVALID"


def test_the_stac_item_query_returns_the_first_tif_asset_of_each_item(monkeypatch):
    import requests

    feature = {"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]]},
               "properties": {}, "assets": {"meta": {"href": "https://x/a.xml"}, "dem": {"href": "https://x/a.TIF"}}}
    bare = {**feature, "assets": {"meta": {"href": "https://x/b.xml"}}}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"type": "FeatureCollection", "features": [feature, bare], "links": []}

    monkeypatch.setattr(requests, "get", lambda *a, **k: Response())
    spec = get_spec("fetch_regional_coastal_dem")
    _, _, links, raw = catalog._query_items(spec, (0, 0, 1, 1))
    assert links == ["https://x/a.TIF", None]
    assert raw == [feature, bare]


def test_the_tnm_item_query_returns_each_items_download_url(monkeypatch):
    import requests

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"total": 1, "items": [{"boundingBox": {"minX": 0, "minY": 0, "maxX": 1, "maxY": 1},
                                           "downloadURL": "https://x/n01w001.tif"}]}

    monkeypatch.setattr(requests, "get", lambda *a, **k: Response())
    _, _, links, raw = catalog._query_items(get_spec("fetch_dem"), (0, 0, 1, 1))
    assert links == ["https://x/n01w001.tif"]
    assert raw == [{"boundingBox": {"minX": 0, "minY": 0, "maxX": 1, "maxY": 1}, "downloadURL": "https://x/n01w001.tif"}]


def test_the_tile_mosaic_rows_declare_no_hook_and_no_helper_module():
    for name, folder in (("fetch_etopo", "ocean"), ("fetch_regional_coastal_dem", "ocean")):
        spec = get_spec(name)
        assert spec.ingest["access"] == "tile_mosaic" and spec.hooks is None
        assert sorted(p.name for p in Path(f"trid3nt/sources/{folder}/{name}").glob("*.py")) == ["__init__.py"]
