"""``fetch_landcover``: NLCD read straight from the MRLC WCS, with a post-emit envelope.

Offline. The network edge is the one GetCoverage the ``landcover.read`` hook sends;
every test hands it a raster body (isolated verification, not product data) and
reads what it asked for. The read folds the background class into the dataset's
nodata, the pre-resolve puts the dataset alias, the parsed vintage, the coverage
identifier, the resolution asked for and the quantized bbox into the cache key, and
the envelope writes the roughness sidecar a solver builder later reads. Covered with
those, the pixel-budget refusal the row's own max_px states."""

from __future__ import annotations

import math

import numpy as np
import pytest
import rasterio
from rasterio.io import MemoryFile

from trid3nt_contracts.execution import LayerURI
from trid3nt.sources._fetch_common import (
    PixelBudgetExceededError,
    round_bbox_to_resolution,
)
from trid3nt.sources._router import router as _router
from trid3nt.sources._router.errors import RouterEmptyError, RouterUpstreamError
from trid3nt.sources._router.transport import TransportUpstreamError
from trid3nt.sources.terrain.fetch_landcover import hooks as lch
from trid3nt.sources._router.spec import compose_specs_from_tree

_FORT_MYERS = [-81.95, 26.55, -81.80, 26.70]

@pytest.fixture(scope="module")
def spec():
    return compose_specs_from_tree()["fetch_landcover"]


def _synth_nlcd_bytes(bounds, arr: np.ndarray) -> bytes:
    """What the service answers: a single-band uint8 NLCD GeoTIFF in EPSG:4326,
    background class and all, with no palette of its own."""
    h, w = arr.shape
    transform = rasterio.transform.from_bounds(*bounds, w, h)
    with MemoryFile() as mem:
        with mem.open(driver="GTiff", height=h, width=w, count=1, dtype="uint8",
                      crs="EPSG:4326", transform=transform) as dst:
            dst.write(arr, 1)
        return mem.read()


def _classified_nlcd(bounds) -> bytes:
    """A 20x20 NLCD raster: real classes + a background(0) patch (over 'ocean')."""
    arr = np.empty((20, 20), dtype="uint8")
    codes = [11, 21, 41, 82, 95]
    for r in range(20):
        arr[r, :] = codes[r % len(codes)]
    arr[:4, :4] = 0  # a background/no-coverage corner (must remap to nodata=255)
    return _synth_nlcd_bytes(bounds, arr)


def _patch_wcs(monkeypatch, body: bytes, content_type: str = "image/tiff") -> dict:
    """Stand in for the MRLC GeoServer: record the GetCoverage it was asked and
    hand back ``body``."""
    asked: dict = {}

    def fake_get(client, url, *, headers=None, params=None):
        asked.update(params or {})
        asked["_url"] = url
        asked["_user_agent"] = (headers or {}).get("User-Agent")
        return body, content_type, url

    monkeypatch.setattr(lch, "get_bytes", fake_get)
    return asked


def _grid_the_session_wrote(bbox, resolution_m: float) -> tuple[int, int]:
    """The (columns, rows) the plugin's raster export writes for a geographic layer:
    the asked metres converted to degrees per axis at the window's centre latitude."""
    phi = math.radians((bbox[1] + bbox[3]) / 2.0)
    per_degree_lat = (
        111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi)
        - 0.0023 * math.cos(6 * phi)
    )
    per_degree_lon = (
        111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi) + 0.118 * math.cos(5 * phi)
    )
    return (
        int(round((bbox[2] - bbox[0]) / (resolution_m / per_degree_lon))),
        int(round((bbox[3] - bbox[1]) / (resolution_m / per_degree_lat))),
    )


def _patch_router_cache(monkeypatch, store):
    from trid3nt.sources.cache import (
        CACHE_BUCKET, ReadThroughResult, cache_path, compute_cache_key as ck, is_cacheable,
    )

    def patched_rt(metadata, params, ext, fetch_fn, **kw):
        if not is_cacheable(metadata):
            return ReadThroughResult(uri=None, data=fetch_fn(), hit=False)
        key = ck(metadata.source_class or metadata.name, params, metadata.ttl_class)
        path = cache_path(metadata.source_class, metadata.ttl_class, key, ext)
        uri = f"s3://{CACHE_BUCKET}/{path}"
        if path in store:
            return ReadThroughResult(uri=uri, data=store[path], hit=True)
        data = fetch_fn()
        store[path] = data
        return ReadThroughResult(uri=uri, data=data, hit=False)

    monkeypatch.setattr(_router, "read_through", patched_rt)


@pytest.fixture(autouse=True)
def _cache(monkeypatch):
    _patch_router_cache(monkeypatch, {})


def test_spec_identity(spec):
    assert spec.name == "fetch_landcover"
    assert spec.shape == "raster-cog"
    assert spec.error_code_prefix == "LANDCOVER"
    assert spec.source_class == "landcover"
    assert spec.output.style["kind"] == "classed"
    assert [11, 11, "#476ba0", "Open Water"] in spec.output.style["classes"]
    assert spec.output.role == "input"
    assert spec.normalize.units == "nlcd_class_code"
    assert spec.hooks.pre_resolve == "landcover.pre_resolve"
    assert spec.hooks.envelope == "landcover.envelope"
    assert spec.cache.ttl_class == "static-30d"
    assert (spec.ingest or {}).get("access") == "library_delegate"
    assert spec.hooks.delegate == "landcover.read"
    assert "qgis_provider" not in spec.ingest
    assert spec.endpoints["data"].url == "https://www.mrlc.gov/geoserver/mrlc_display/wcs"
    wcs = spec.ingest["wcs"]
    assert wcs["version"] == "1.0.0" and wcs["max_px"] == 4000
    assert wcs["nodata_sentinel"] == 0
    assert 2021 in {int(k) for k in wcs["coverage_by_year"]}
    assert spec.ingest["serialize"] == {"nodata": 255, "dtype": "uint8"}


def test_pre_resolve_alias_and_vintage(spec):
    r = lch.pre_resolve(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd", "resolution_m": 30})
    assert r["dataset"] == "nlcd_2021"
    assert r["vintage_year"] == 2021
    assert r["resolution_m"] == 30
    assert r["coverage"] == "mrlc_display:NLCD_2021_Land_Cover_L48"
    assert r["downsampled"] is False
    r2 = lch.pre_resolve(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd_2019", "resolution_m": 30})
    assert r2["vintage_year"] == 2019


def test_past_budget_refuses_before_the_service_is_asked(spec, monkeypatch):
    """A ~8-degree-wide AOI at 30 m blows the 4000 px/axis budget the row states:
    REFUSED naming the budget and the spacing that fits, never handed back
    coarser than asked, and no request leaves the box."""
    wa = [-124.8, 45.5, -116.9, 49.0]
    asked = _patch_wcs(monkeypatch, b"")
    with pytest.raises(PixelBudgetExceededError) as ei:
        lch.read(spec, {"bbox": wa, "resolution_m": 30, "coverage": "c"}, timeout_s=1.0)
    assert "4000 px/axis" in str(ei.value)
    assert "resolution_m=30" in str(ei.value)
    assert asked == {}


def test_pre_resolve_at_fitting_resolution_serves(spec):
    wa = [-124.8, 45.5, -116.9, 49.0]
    r = lch.pre_resolve(spec, {"bbox": wa, "dataset": "nlcd_2021", "resolution_m": 300})
    assert r["resolution_m"] == 300
    assert r["downsampled"] is True


def test_pre_resolve_bad_dataset(spec):
    with pytest.raises(Exception) as ei:
        lch.pre_resolve(spec, {"bbox": list(_FORT_MYERS), "dataset": "usgs_nlcd_2023"})
    assert getattr(ei.value, "error_code", "") == "LANDCOVER_INPUT_ERROR"


def test_pre_resolve_esa_not_implemented(spec):
    with pytest.raises(Exception) as ei:
        lch.pre_resolve(spec, {"bbox": list(_FORT_MYERS), "dataset": "esa_worldcover_2021"})
    assert "LANDCOVER" in getattr(ei.value, "error_code", "")


def test_route_continent_scale_ceiling(spec):
    """A continent-scale bbox (> 5e6 km^2) is refused by the gates.max_bbox_km2
    ceiling (the twin's BboxInvalidError, now a typed router input error)."""
    whole_conus = [-125.0, 24.0, -66.0, 50.0]  # ~8e6 km^2
    with pytest.raises(Exception) as ei:
        _router.route(spec, {"bbox": whole_conus, "dataset": "nlcd_2021", "resolution_m": 600})
    assert "LANDCOVER" in getattr(ei.value, "error_code", "")


def test_full_route_asks_the_wcs_and_folds_the_background(spec, monkeypatch):
    q = round_bbox_to_resolution(tuple(_FORT_MYERS), 30)
    asked = _patch_wcs(monkeypatch, _classified_nlcd(q))
    store: dict[str, bytes] = {}
    _patch_router_cache(monkeypatch, store)  # replaces the autouse store with this one

    out = _router.route(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd_2021", "resolution_m": 30})
    assert type(out) is LayerURI
    assert out.layer_type == "raster"
    assert out.style["kind"] == "classed"
    assert out.role == "input"
    assert out.units == "nlcd_class_code"
    assert out.uri.startswith("s3://")
    assert out.name == "NLCD Land Cover (2021)"
    assert out.notes == []
    # What the delivered grid measures: nothing here is declared.
    with MemoryFile(next(iter(store.values()))) as mem, mem.open() as delivered:
        assert out.resolution_m == pytest.approx(abs(delivered.transform.e) * 111_320.0, rel=1e-3)
    assert 0.0 < out.coverage_fraction <= 1.0
    assert out.crs_authid == "EPSG:4326"

    assert asked["_url"] == "https://www.mrlc.gov/geoserver/mrlc_display/wcs"
    assert asked["_user_agent"] == spec.auth.user_agent
    assert asked["SERVICE"] == "WCS" and asked["VERSION"] == "1.0.0"
    assert asked["REQUEST"] == "GetCoverage"
    assert asked["COVERAGE"] == "mrlc_display:NLCD_2021_Land_Cover_L48"
    assert asked["CRS"] == "EPSG:4326" and asked["FORMAT"] == "GeoTIFF"
    assert [float(v) for v in asked["BBOX"].split(",")] == list(q)

    cog = next(iter(store.values()))
    with MemoryFile(cog) as mem, mem.open() as ds:
        assert str(ds.dtypes[0]) == "uint8"
        assert ds.nodata == 255
        arr = ds.read(1)
        # Background (0) folded into the dataset's nodata (255); classes kept.
        assert 0 not in np.unique(arr)
        assert {11, 21, 41, 82, 95} & set(np.unique(arr).tolist())


@pytest.mark.parametrize("year", [2001, 2016, 2019])
def test_each_vintage_names_its_own_coverage(spec, monkeypatch, year):
    q = round_bbox_to_resolution(tuple(_FORT_MYERS), 30)
    asked = _patch_wcs(monkeypatch, _classified_nlcd(q))
    _router.route(spec, {"bbox": list(_FORT_MYERS), "dataset": f"nlcd_{year}", "resolution_m": 30})
    assert asked["COVERAGE"] == f"mrlc_display:NLCD_{year}_Land_Cover_L48"


@pytest.mark.parametrize("res", [30, 60, 300])
def test_the_grid_asked_is_the_grid_the_session_wrote(spec, monkeypatch, res):
    """The request box and the WIDTH x HEIGHT it carries are the window and the
    columns x rows the plugin's export wrote for the same row, at every rung."""
    q = round_bbox_to_resolution(tuple(_FORT_MYERS), res)
    asked = _patch_wcs(monkeypatch, _classified_nlcd(q))
    _router.route(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd_2021", "resolution_m": res})
    cols, rows = _grid_the_session_wrote(q, res)
    assert [float(v) for v in asked["BBOX"].split(",")] == list(q)
    assert (int(asked["WIDTH"]), int(asked["HEIGHT"])) == (cols, rows)


def test_a_finer_ask_than_native_is_served_at_native(spec, monkeypatch):
    q = round_bbox_to_resolution(tuple(_FORT_MYERS), 30)
    asked = _patch_wcs(monkeypatch, _classified_nlcd(q))
    _router.route(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd_2021", "resolution_m": 10})
    assert (int(asked["WIDTH"]), int(asked["HEIGHT"])) == _grid_the_session_wrote(q, 30)


def test_a_window_of_nothing_but_background_is_no_coverage(spec, monkeypatch):
    q = round_bbox_to_resolution(tuple(_FORT_MYERS), 30)
    _patch_wcs(monkeypatch, _synth_nlcd_bytes(q, np.zeros((8, 8), dtype="uint8")))
    with pytest.raises(RouterEmptyError):
        _router.route(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd_2021", "resolution_m": 30})


def test_a_service_exception_body_is_upstream_not_a_raster(spec, monkeypatch):
    _patch_wcs(monkeypatch, b"<ServiceExceptionReport/>", "application/vnd.ogc.se_xml")
    with pytest.raises(RouterUpstreamError) as ei:
        _router.route(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd_2021", "resolution_m": 30})
    assert "ServiceExceptionReport" in str(ei.value)


def test_a_transport_failure_is_upstream(spec, monkeypatch):
    def boom(*a, **k):
        raise TransportUpstreamError("connection refused")

    monkeypatch.setattr(lch, "get_bytes", boom)
    with pytest.raises(RouterUpstreamError):
        _router.route(spec, {"bbox": list(_FORT_MYERS), "dataset": "nlcd_2021", "resolution_m": 30})
