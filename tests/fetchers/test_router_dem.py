"""``fetch_dem`` as a tile-mosaic router source over the TNM 1/3 arc-second items its record lists.

Offline. The network edges are the TNM item list (``catalog._query_items``) and the tiles
(``rasterio.open`` of ``/vsicurl/<url>``, answered here by small GeoTIFFs on disk); what is
exercised is the decisions - which tiles are read, what is refused under which code, and what
the grid measures of itself."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import rasterio
import rasterio.warp
from rasterio.transform import from_origin
from shapely.geometry import box

from trid3nt.entries import CATALOGS
from trid3nt.sources import catalog
from trid3nt.sources._fetch_common import PixelBudgetExceededError
from trid3nt.sources._router.errors import RouterEmptyError, RouterInputError, RouterUpstreamError
from trid3nt.sources._router.registration import get_spec
from trid3nt.tools import RegisteredTool
from trid3nt_contracts.execution import LayerURI

FORT_MYERS_BBOX = (-81.9, 26.55, -81.8, 26.68)
_WA_STATE_BBOX = (-124.837922, 45.543029, -116.914037, 49.003324)
_TILE_URL = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/current/n27w082/USGS_13_n27w082.tif"

fetch_dem = CATALOGS["source"]["fetch_dem"].fn


def _elevation(lon, lat):
    return 100.0 * (np.asarray(lon) + 82.0) + 10.0 * (np.asarray(lat) - 26.0)


def _write_tile(path: Path, bounds, cell_deg: float, *, sparse: bool = False) -> Path:
    """A NAD83 GeoTIFF whose elevation is a plane of longitude and latitude, nodata -999999 as the TNM tiles state; ``sparse`` states the grid and holds no block."""
    west, south, east, north = bounds
    width, height = round((east - west) / cell_deg), round((north - south) / cell_deg)
    with rasterio.open(path, "w", driver="GTiff", width=width, height=height, count=1, dtype="float32",
                       crs="EPSG:4269", transform=from_origin(west, north, cell_deg, cell_deg),
                       nodata=-999999.0, tiled=True, blockxsize=256, blockysize=256, sparse_ok=True) as dst:
        if not sparse:
            lon = west + (np.arange(width) + 0.5) * cell_deg
            lat = north - (np.arange(height) + 0.5) * cell_deg
            dst.write(_elevation(lon[None, :], lat[:, None]).astype("float32"), 1)
    return path


@pytest.fixture
def tnm(monkeypatch, tmp_path):
    """Serve the TNM item list and its tiles from disk: ``serve(bounds, cell_deg, url)`` adds one item."""
    items, files = [], {}
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, "_query_items", lambda spec, bounds: (
        [geometry for geometry, _, _ in items], [], [link for _, link, _ in items], [raw for _, _, raw in items]))
    real_open = rasterio.open

    def opener(path, *args, **kwargs):
        if isinstance(path, str) and path.startswith("/vsicurl/"):
            path = files.get(path[len("/vsicurl/"):], str(tmp_path / "absent.tif"))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(rasterio, "open", opener)

    def serve(bounds, cell_deg=0.001, url=_TILE_URL, readable=True, sparse=False):
        if readable:
            files[url] = str(_write_tile(tmp_path / f"tile-{len(items)}.tif", bounds, cell_deg, sparse=sparse))
        items.append((box(*bounds), url, {"title": f"USGS 1/3 arc-second {len(items)}", "downloadURL": url,
                                          "vendor": {"kept": True}}))

    return serve


def _patch_copernicus_seam(monkeypatch, **mock_kw):
    orig = CATALOGS["source"]["fetch_copernicus_dem"]
    spy = MagicMock(**mock_kw)
    monkeypatch.setitem(CATALOGS["source"], "fetch_copernicus_dem",
                        RegisteredTool(metadata=orig.metadata, fn=spy, module=orig.module))
    return spy


def _fake_copernicus_layer(bbox=None, **_kw):
    return LayerURI(layer_id="copdem-glo30-test", name="Copernicus GLO-30 DEM (30m)", layer_type="raster",
                    uri="s3://trid3nt-cache/cache/static-30d/copernicus_dem/fake.tif", role="input",
                    units="meters", bbox=tuple(bbox))


def test_the_record_reads_the_tnm_items_through_the_tile_mosaic_with_no_hook_of_its_own():
    spec = get_spec("fetch_dem")
    assert spec.ingest["access"] == "tile_mosaic" and spec.hooks is None
    assert spec.items.endpoint == "tnm" and spec.items.format == "tnm"
    assert importlib.util.find_spec("trid3nt.sources.terrain.fetch_dem.hooks") is None
    folder = Path("trid3nt/sources/terrain/fetch_dem")
    assert sorted(p.name for p in folder.glob("*.py")) == ["__init__.py"]


def test_fetch_dem_is_registered_with_static_30d():
    entry = CATALOGS["source"]["fetch_dem"]
    assert entry.metadata.ttl_class == "static-30d"
    assert entry.metadata.source_class == "dem"
    assert entry.metadata.cacheable is True


def test_fetch_dem_reads_the_tile_onto_the_aois_own_utm_grid_at_the_spacing_asked(tnm, fake_s3):
    tnm((-81.95, 26.5, -81.75, 26.75), cell_deg=0.0001)
    layer = fetch_dem(bbox=FORT_MYERS_BBOX, resolution_m=30)
    assert type(layer) is LayerURI
    assert layer.layer_type == "raster" and layer.role == "input" and layer.units == "meters"
    assert layer.uri.startswith("s3://trid3nt-cache/cache/static-30d/dem/") and layer.uri.endswith(".tif")
    assert layer.vertical_datum == "NAVD88"
    assert layer.crs_authid == "EPSG:32617"
    assert layer.coverage_fraction > 0.999
    (key,) = [k for k in fake_s3.store if k.endswith(".tif") and not k.endswith(".items.tif")]
    import io
    with rasterio.open(io.BytesIO(fake_s3.store[key])) as grid:
        assert abs(grid.transform.a) == pytest.approx(30.0) and abs(grid.transform.e) == pytest.approx(30.0)
        values = grid.read(1)
        x, y = grid.transform * (grid.width // 2 + 0.5, grid.height // 2 + 0.5)
        lon, lat = rasterio.warp.transform(grid.crs, "EPSG:4326", [x], [y])
        mid = values[grid.height // 2, grid.width // 2]
        expected = float(_elevation(lon[0], lat[0]))
    assert np.isfinite(values).all()
    assert mid == pytest.approx(expected, abs=0.5)


def test_the_sidecar_names_the_tnm_item_that_painted_exactly_as_the_query_returned_it(tnm, fake_s3):
    from types import SimpleNamespace

    from trid3nt.sources import metadata

    tnm((-82.0, 26.0, -81.0, 27.0))
    layer = fetch_dem(bbox=FORT_MYERS_BBOX, resolution_m=30)
    held = metadata.sidecar(SimpleNamespace(metadata_uri=layer.metadata_uri))
    assert held["items"] == [{"title": "USGS 1/3 arc-second 0", "downloadURL": _TILE_URL, "vendor": {"kept": True}}]


def test_a_bbox_past_the_continent_ceiling_refuses_by_its_own_code():
    with pytest.raises(RouterInputError, match="5000000") as raised:
        fetch_dem(bbox=(-125.0, 24.0, -66.0, 50.0), resolution_m=900)
    assert raised.value.error_code == "DEM_INPUT_INVALID"


def test_a_grid_past_the_pixel_budget_refuses_naming_the_spacing_that_fits(tnm, fake_s3):
    tnm((-125.0, 45.0, -116.0, 50.0), cell_deg=0.0001, sparse=True)
    with pytest.raises(PixelBudgetExceededError) as raised:
        fetch_dem(bbox=_WA_STATE_BBOX, resolution_m=30)
    message = str(raised.value)
    assert "resolution_m=30" in message and "the finest spacing that fits this bbox" in message
    assert fake_s3.store == {}


def test_the_same_state_at_a_fitting_spacing_serves(tnm, fake_s3):
    tnm((-125.0, 45.0, -116.0, 50.0), cell_deg=0.01)
    layer = fetch_dem(bbox=_WA_STATE_BBOX, resolution_m=200)
    assert layer.crs_authid.startswith("EPSG:326")


def test_the_cache_key_is_the_asked_bbox_and_resolution():
    from trid3nt.sources._router.router import prospective_cache_key

    spec = get_spec("fetch_dem")
    asked = {"bbox": FORT_MYERS_BBOX, "resolution_m": 10}
    key = prospective_cache_key(spec, asked)
    assert key is not None
    assert prospective_cache_key(spec, {**asked, "source": "auto"}) == key
    assert prospective_cache_key(spec, {**asked, "resolution_m": 30}) != key
    assert prospective_cache_key(spec, {**asked, "bbox": _WA_STATE_BBOX}) != key


def test_an_aoi_no_tnm_item_reaches_refuses_as_a_coverage_gap_naming_the_copernicus_retry(tnm, monkeypatch):
    """A non-US AOI lists no 3DEP tile: the refusal names the global model as the user's retry and substitutes nothing."""
    spy = _patch_copernicus_seam(monkeypatch, side_effect=_fake_copernicus_layer)
    with pytest.raises(RouterEmptyError) as raised:
        fetch_dem(bbox=(7.0, 45.0, 8.0, 46.0), resolution_m=10)
    assert raised.value.error_code == "DEM_COVERAGE_GAP"
    assert 'source="copernicus"' in str(raised.value)
    spy.assert_not_called()


def test_an_item_list_that_cannot_be_read_stops_and_asks_rather_than_swapping_datasets(monkeypatch):
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, "_query_items", lambda spec, bounds: (_ for _ in ()).throw(OSError("503")))
    spy = _patch_copernicus_seam(monkeypatch, side_effect=_fake_copernicus_layer)
    with pytest.raises(RouterUpstreamError) as raised:
        fetch_dem(bbox=FORT_MYERS_BBOX, resolution_m=10)
    message = str(raised.value)
    assert raised.value.error_code == "DEM_UPSTREAM_ERROR" and raised.value.retryable is True
    assert 'source="copernicus"' in message and "lidar" in message.lower() and "radar" in message.lower()
    spy.assert_not_called()


def test_tiles_that_cannot_be_read_refuse_and_name_the_same_retry(tnm, monkeypatch, fake_s3):
    tnm((-82.0, 26.0, -81.0, 27.0), readable=False)
    spy = _patch_copernicus_seam(monkeypatch, side_effect=_fake_copernicus_layer)
    with pytest.raises(RouterEmptyError) as raised:
        fetch_dem(bbox=FORT_MYERS_BBOX, resolution_m=10)
    assert raised.value.error_code == "DEM_COVERAGE_GAP" and 'source="copernicus"' in str(raised.value)
    spy.assert_not_called()
    assert fake_s3.store == {}


def test_every_remote_read_carries_a_request_timeout():
    from trid3nt.sources._tile_mosaic import VSICURL_ENV

    assert float(VSICURL_ENV["GDAL_HTTP_TIMEOUT"]) > 0 and float(VSICURL_ENV["GDAL_HTTP_CONNECTTIMEOUT"]) > 0


@pytest.mark.parametrize("alias", ["copernicus", "COPERNICUS", "cop-dem-glo-30", "glo-30", "glo30", "copernicus_glo30"])
def test_source_copernicus_is_served_verbatim_by_its_sibling_and_never_reads_a_tnm_tile(monkeypatch, fake_s3, alias):
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, "_query_items", lambda spec, bounds: pytest.fail("the TNM list must not be asked"))
    spy = _patch_copernicus_seam(monkeypatch, side_effect=_fake_copernicus_layer)
    layer = fetch_dem(bbox=FORT_MYERS_BBOX, resolution_m=10, source=alias)
    spy.assert_called_once_with(bbox=FORT_MYERS_BBOX)
    assert "Copernicus GLO-30" in layer.name and "copernicus_dem" in layer.uri
    assert not any("/static-30d/dem/" in k for k in fake_s3.store), fake_s3.store
