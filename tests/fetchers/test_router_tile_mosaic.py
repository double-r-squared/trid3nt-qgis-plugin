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
    monkeypatch.setattr(tile_mosaic, "painted_mosaic", lambda *_a, **_kw: (grid.copy(), transform, crs, [True], np.zeros(grid.shape, dtype="int32")))
    return grid


def test_the_etopo_grid_is_arithmetic_from_its_declared_template():
    spec = get_spec("noaa.ncei.etopo_2022")
    urls = tile_mosaic.grid_urls(spec.ingest["tile_mosaic"]["grid"], (-85.75, 29.55, -85.25, 30.20))
    assert [u.rsplit("/", 1)[1] for u in urls] == [_ETOPO.format("N30W090"), _ETOPO.format("N45W090")]
    south = tile_mosaic.grid_urls(spec.ingest["tile_mosaic"]["grid"], (10.0, -20.0, 12.0, -18.0))
    assert [u.rsplit("/", 1)[1] for u in south] == [_ETOPO.format("S15E000")]


def test_etopo_reads_all_tiles(monkeypatch):
    spec, params = _params("noaa.ncei.etopo_2022", bbox=[-180.0, -60.0, 180.0, 60.0])
    seen = []

    def capture(urls, *args, **kwargs):
        seen.extend(urls)
        raise StopIteration

    monkeypatch.setattr(tile_mosaic, "painted_mosaic", capture)
    with pytest.raises(StopIteration):
        tile_mosaic.read(spec, params)
    assert len(seen) == 192


def test_etopo_asked_for_the_sea_floor_keeps_the_cells_below_its_zero(monkeypatch):
    """On the recorded Washington-shore answer the sea floor is the 25 cells at or below ETOPO's zero."""
    whole = _recorded_mosaic(monkeypatch, "washington_coast_bbox.tif")
    bbox = [-124.192, 47.092, -124.149, 47.16]
    spec, params = _params("noaa.ncei.etopo_2022", bbox=bbox, surface="sea_floor")
    grid, _t, _c = tile_mosaic.read(spec, params)
    assert int(np.isfinite(grid).sum()) == 25
    assert np.array_equal(grid[np.isfinite(grid)], whole[whole <= 0.0])
    spec, params = _params("noaa.ncei.etopo_2022", bbox=bbox)
    relief, _t, _c = tile_mosaic.read(spec, params)
    assert int(np.isfinite(relief).sum()) == 252


def test_etopo_asked_for_the_sea_floor_inland_holds_nothing(monkeypatch):
    _recorded_mosaic(monkeypatch, "etowah_bbox.tif")
    spec, params = _params("noaa.ncei.etopo_2022", bbox=[-85.240008, 33.991712, -84.727005, 34.423822],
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

    def merged(sources, target_crs, bbox, *, source="", datum=None):
        seen.update(sources=sources, target_crs=target_crs)
        return np.ones((2, 2), dtype="float32"), "T", target_crs, [True], np.zeros((2, 2), dtype="int32")

    monkeypatch.setattr(tile_mosaic, "painted_mosaic", merged)
    monkeypatch.setattr(tile_mosaic, "record_item_metadata", lambda items, footprints: seen.update(
        items=items, footprints=footprints))
    spec, params = _params("noaa.ncei.regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78])
    grid, transform, crs = tile_mosaic.read(spec, params)
    assert seen["sources"] == [f"/vsicurl/{near}"]
    assert crs == seen["target_crs"] == "EPSG:32610"
    # The sidecar names the item that painted, exactly as the catalog returned it, and the footprint it painted from.
    assert seen["items"] == [{"id": "item-0", "vendor": {"kept": [0]}}]
    assert [f.bounds for f in seen["footprints"]] == [(-124.2, 40.7, -124.1, 40.8)]


def _read_cached(monkeypatch, footprints, winner):
    """One fetch of the regional DEM through the cache: tiles at ``footprints``, the mosaic naming ``winner`` per cell."""
    from types import SimpleNamespace

    from rasterio.transform import from_origin

    from trid3nt.sources import cache

    _stac_items(monkeypatch, [(f, f"https://x/dem/{n}.tif") for n, f in enumerate(footprints)])
    calls = []

    def merged(sources, target_crs, bbox, *, source="", datum=None):
        calls.append(1)
        return (np.ones(winner.shape, dtype="float32"), from_origin(0.0, 1.0, 0.5, 0.5), "EPSG:4326",
                [True] * len(sources), winner)

    monkeypatch.setattr(tile_mosaic, "painted_mosaic", merged)
    spec, params = _params("noaa.ncei.regional_coastal_dem", bbox=[0.0, 0.0, 1.0, 1.0])
    meta = SimpleNamespace(name="m", ttl_class="static-30d", source_class="demo", cacheable=True)
    result = cache.read_through(meta, {"a": len(footprints)}, "tif", lambda: (tile_mosaic.read(spec, params), b"x")[1],
                                provenance=cache.ProvenanceRecorder())
    return result, calls


def test_overlapping_used_tiles_write_an_index_of_which_painted_each_cell_and_it_survives_a_hit(fake_s3, monkeypatch):
    from types import SimpleNamespace

    from trid3nt.sources import metadata

    footprints = [box(0.0, 0.0, 1.0, 1.0), box(0.0, 0.0, 0.5, 1.0)]
    winner = np.array([[1, 0], [1, 0]], dtype="int32")
    first, calls = _read_cached(monkeypatch, footprints, winner)
    again, calls2 = _read_cached(monkeypatch, footprints, winner)
    assert first.hit is False and again.hit is True and calls == [1] and calls2 == []
    held = metadata.sidecar(SimpleNamespace(metadata_uri=again.metadata_uri))
    assert held["item_index"].endswith(".items.tif") and held["item_index"].split("/", 3)[3] in fake_s3.store
    layer = SimpleNamespace(metadata_uri=again.metadata_uri)
    # Both footprints hold the left column; the index says the second tile painted it, the first the right.
    assert [i["id"] for i in metadata.item_at(layer, 0.25, 0.5)] == ["item-1"]
    assert [i["id"] for i in metadata.item_at(layer, 0.75, 0.5)] == ["item-0"]
    assert metadata.item_at(layer, 5.0, 5.0) == []


def test_tiles_that_do_not_overlap_write_no_index(fake_s3, monkeypatch):
    from types import SimpleNamespace

    from trid3nt.sources import metadata

    footprints = [box(0.0, 0.0, 0.5, 1.0), box(0.5, 0.0, 1.0, 1.0)]
    result, _ = _read_cached(monkeypatch, footprints, np.array([[0, 1], [0, 1]], dtype="int32"))
    assert "item_index" not in metadata.sidecar(SimpleNamespace(metadata_uri=result.metadata_uri))
    assert not [k for k in fake_s3.store if k.endswith(".items.tif")]
    assert [i["id"] for i in metadata.item_at(SimpleNamespace(metadata_uri=result.metadata_uri), 0.75, 0.5)] == ["item-1"]


def test_an_aoi_no_item_reaches_refuses_as_a_coverage_gap(monkeypatch):
    _stac_items(monkeypatch, [(box(-120.0, 40.7, -119.9, 40.8), "https://x/dem/far.tif")])
    spec, params = _params("noaa.ncei.regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78])
    with pytest.raises(RouterEmptyError) as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == "REGIONAL_COASTAL_DEM_COVERAGE_GAP"


def test_an_item_list_that_cannot_be_read_refuses_rather_than_skipping(monkeypatch):
    """A fine bed silently skipped is a coarser answer nobody was told about."""
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, "_query_items", lambda spec, bounds: (_ for _ in ()).throw(OSError("no route")))
    spec, params = _params("noaa.ncei.regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78])
    with pytest.raises(RouterUpstreamError) as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == "REGIONAL_COASTAL_DEM_UPSTREAM_ERROR"


def test_all_regional_items(monkeypatch):
    _stac_items(monkeypatch, [(box(-124.2, 40.7, -124.1, 40.8), f"https://x/{n}.tif") for n in range(65)])
    spec, params = _params("noaa.ncei.regional_coastal_dem", bbox=[-124.20, 40.74, -124.15, 40.78])
    seen = []

    def capture(urls, *args, **kwargs):
        seen.extend(urls)
        raise StopIteration

    monkeypatch.setattr(tile_mosaic, "painted_mosaic", capture)
    with pytest.raises(StopIteration):
        tile_mosaic.read(spec, params)
    assert len(seen) == 65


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
    spec = get_spec("noaa.ncei.regional_coastal_dem")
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
    _, _, links, raw = catalog._query_items(get_spec("usgs.three_dep.one_3_arcsec"), (0, 0, 1, 1))
    assert links == ["https://x/n01w001.tif"]
    assert raw == [{"boundingBox": {"minX": 0, "minY": 0, "maxX": 1, "maxY": 1}, "downloadURL": "https://x/n01w001.tif"}]


def test_the_tile_mosaic_rows_declare_no_hook_and_no_helper_module():
    for name in ("noaa.ncei.etopo_2022", "noaa.ncei.regional_coastal_dem", "noaa.ncei.cudem.one_9_arcsec",
                 "noaa.ocs.bluetopo"):
        spec = get_spec(name)
        assert spec.ingest["access"] == "tile_mosaic" and spec.hooks is None
        assert sorted(p.name for p in Path("trid3nt/sources").joinpath(*name.split(".")).glob("*.py")) == ["__init__.py"]


_NEARSHORE = (("noaa.ncei.cudem.one_9_arcsec", "CUDEM", [-85.45, 29.80, -85.30, 29.95]),
              ("noaa.ocs.bluetopo", "BLUETOPO", [-76.34, 36.93, -76.28, 36.98]))


@pytest.mark.parametrize("name,prefix,bbox", _NEARSHORE)
def test_a_tile_naming_another_datum_refuses_under_the_rows_own_code_and_the_reader_is_handed_the_declared_datum(
        monkeypatch, name, prefix, bbox):
    from trid3nt.sources._tile_mosaic import DatumMismatch

    _stac_items(monkeypatch, [(box(*bbox), "https://x/dem/tile.tif")])
    seen = {}

    def merged(sources, target_crs, bbox, *, source="", datum=None):
        seen["datum"] = datum
        raise DatumMismatch("/vsicurl/https://x/dem/tile.tif states the vertical datum MSL height but the record declares NAVD88")

    monkeypatch.setattr(tile_mosaic, "painted_mosaic", merged)
    spec, params = _params(name, bbox=bbox)
    with pytest.raises(RouterInputError, match="MSL height") as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == f"{prefix}_DATUM_MISMATCH" and raised.value.retryable is False
    assert seen["datum"] == "NAVD88"


@pytest.mark.parametrize("name,prefix,bbox", _NEARSHORE)
def test_an_aoi_no_published_tile_reaches_refuses_as_the_rows_coverage_gap_closed_by_its_hint(monkeypatch, name, prefix, bbox):
    _stac_items(monkeypatch, [(box(-120.0, 40.7, -119.9, 40.8), "https://x/dem/far.tif")])
    spec, params = _params(name, bbox=bbox)
    with pytest.raises(RouterEmptyError, match="No other dataset was substituted") as raised:
        tile_mosaic.read(spec, params)
    assert raised.value.error_code == f"{prefix}_COVERAGE_GAP"


@pytest.mark.parametrize("name,prefix,bbox", _NEARSHORE)
def test_all_nearshore_tiles(monkeypatch, name, prefix, bbox):
    _stac_items(monkeypatch, [(box(*bbox), f"https://x/{n}.tif") for n in range(65)])
    spec, params = _params(name, bbox=bbox)
    seen = []

    def capture(urls, *args, **kwargs):
        seen.extend(urls)
        raise StopIteration

    monkeypatch.setattr(tile_mosaic, "painted_mosaic", capture)
    with pytest.raises(StopIteration):
        tile_mosaic.read(spec, params)
    assert len(seen) == 65


def test_item_index_keeps_tile_65535_distinct_from_nodata(monkeypatch):
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin

    index = []
    monkeypatch.setattr(tile_mosaic, "record_item_index", index.append)
    count = 65536
    tile_mosaic._record_overlap([("url", box(0, 0, 1, 1), {})] * count, [True] * count,
                                np.array([[65535, -1]]), from_origin(0, 1, 1, 1), "EPSG:4326", (0, 0, 1, 1))
    with MemoryFile(index[0]) as memory, memory.open() as raster:
        assert raster.read(1, masked=True).tolist() == [[65535, None]]
