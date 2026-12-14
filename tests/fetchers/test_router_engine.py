"""Offline tests for the router engine and its promotion path.

``validate_params`` refuses a missing required param, a bad enum, a bad bbox, an
out-of-gate region and an over-ceiling date range, all typed and without network.
The synthesized metadata and payload estimators match their models, ``route``
writes the right cache path and hits on the second call, and a row promotes."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from trid3nt_contracts.execution import LayerURI
from trid3nt_contracts.source_spec import SourceSpec
from trid3nt_contracts.tool_registry import AtomicToolMetadata
from trid3nt.entries import CATALOGS
from trid3nt.tools import RegisteredTool

SOURCE_ENTRIES = CATALOGS["source"]
from trid3nt.sources._router import registration, router
from trid3nt.sources._router.errors import RouterInputError
from trid3nt.sources._router.executors import raster_cog

_PINNED_NOW = datetime(2026, 7, 28, 12, 0, 0, tzinfo=timezone.utc)


def _raster_spec(**over) -> SourceSpec:
    base = {
        "name": "fetch_demo_raster",
        "source_class": "demo_raster",
        "shape": "raster-cog",
        "endpoints": {"data": {"url": "http://example.test/data.nc"}},
        "params": {
            "bbox": {"type": "bbox", "required": True, "quantize": "round_6dp"},
            "variable": {"type": "enum", "values": ["fm100", "pr"], "required": True},
            "start_date": {"type": "iso_date", "required": True},
            "end_date": {"type": "iso_date", "required": True, "max_range_days": 366},
        },
        "gates": {"conus_only": True},
        "ingest": {"access": "opendap"},
        "normalize": {"crs": "EPSG:4326", "units": "Percent"},
        "output": {"layer_type": "raster", "ext": "tif", "role": "primary", "style": {"kind": "continuous"}},
        "cache": {"ttl_class": "static-30d"},
        "payload_estimate": {"model": "bbox_area", "mb_per_sq_deg": 0.01, "floor_mb": 0.01},
    }
    base.update(over)
    return SourceSpec.model_validate(base)




def test_validate_required_missing_raises_typed():
    spec = _raster_spec()
    with pytest.raises(RouterInputError) as ei:
        router.validate_params(spec, {"variable": "fm100", "start_date": "2026-07-01", "end_date": "2026-07-03"})
    assert ei.value.error_code == "DEMO_RASTER_INPUT_ERROR"
    assert ei.value.retryable is False


def test_validate_bad_enum_raises():
    spec = _raster_spec()
    with pytest.raises(RouterInputError):
        router.validate_params(spec, {
            "bbox": [-117.5, 33.5, -116.5, 34.5], "variable": "NOPE",
            "start_date": "2026-07-01", "end_date": "2026-07-03",
        })


def test_validate_degenerate_bbox_raises():
    spec = _raster_spec()
    with pytest.raises(RouterInputError):
        router.validate_params(spec, {
            "bbox": [-116.5, 34.5, -117.5, 33.5], "variable": "fm100",  # min>max
            "start_date": "2026-07-01", "end_date": "2026-07-03",
        })


def test_conus_gate_rejects_offshore_bbox():
    spec = _raster_spec()
    with pytest.raises(RouterInputError) as ei:
        router.validate_params(spec, {
            "bbox": [10.0, 40.0, 11.0, 41.0], "variable": "fm100",  # Europe
            "start_date": "2026-07-01", "end_date": "2026-07-03",
        })
    assert "CONUS" in str(ei.value)


def test_date_range_ceiling_enforced():
    spec = _raster_spec()
    with pytest.raises(RouterInputError):
        router.validate_params(spec, {
            "bbox": [-117.5, 33.5, -116.5, 34.5], "variable": "fm100",
            "start_date": "2024-01-01", "end_date": "2026-07-03",  # > 366 days
        })


def test_validate_quantizes_and_defaults():
    spec = _raster_spec(params={
        "bbox": {"type": "bbox", "required": True, "quantize": "round_6dp"},
        "variable": {"type": "enum", "values": ["fm100", "pr"], "default": "fm100"},
    })
    out = router.validate_params(spec, {"bbox": [-117.5000004, 33.5, -116.5, 34.5000009]})
    assert out["variable"] == "fm100"  # default applied
    assert out["bbox"][0] == pytest.approx(-117.5, abs=1e-6)  # quantized to 6dp
    assert out["bbox"] == [round(v, 6) for v in out["bbox"]]




def test_synthesize_metadata_mirrors_twin():
    spec = _raster_spec()
    md = router.synthesize_metadata(spec)
    assert isinstance(md, AtomicToolMetadata)
    assert md.name == "fetch_demo_raster"
    assert md.ttl_class == "static-30d"
    assert md.source_class == "demo_raster"
    assert md.cacheable is True


def test_a_fetch_the_estimate_puts_over_the_threshold_is_warned_never_refused(monkeypatch):
    from trid3nt.inputs import review

    spec = _raster_spec()
    warned = []
    monkeypatch.setattr(review, "warn", lambda text, hint=None: warned.append((text, hint)))
    monkeypatch.setattr(router, "synthesize_payload_estimator", lambda _spec: lambda **_params: 80.0)
    router._warn_payload(spec, {"bbox": [-117.5, 33.5, -116.5, 34.5]})
    (text, hint), = warned
    assert text == "demo_raster: about 80 MB to fetch." or "about 80 MB" in text
    assert hint
    warned.clear()
    monkeypatch.setattr(router, "synthesize_payload_estimator", lambda _spec: lambda **_params: 3.0)
    router._warn_payload(spec, {})
    assert warned == []
    monkeypatch.setattr(router, "synthesize_payload_estimator", lambda _spec: lambda **_params: 1 / 0)
    router._warn_payload(spec, {})
    assert warned == []


def test_payload_estimator_bbox_area():
    spec = _raster_spec()
    est = router.synthesize_payload_estimator(spec)
    mb = est(bbox=[-117.5, 33.5, -116.5, 34.5])  # 1 deg^2
    assert mb == pytest.approx(0.01, abs=1e-6)
    assert est(bbox=[-100.0, 40.0, -99.9, 40.0]) >= 0.01  # floor holds


def test_payload_estimator_per_station_scales_with_days():
    spec = SourceSpec.model_validate({
        "name": "s", "source_class": "s", "shape": "station-timeseries-fgb",
        "endpoints": {"data": {"url": "http://x"}},
        "params": {"bbox": {"type": "bbox", "required": True}},
        "output": {"layer_type": "vector", "ext": "fgb", "style": {"kind": "continuous"}},
        "cache": {"ttl_class": "dynamic-1h"},
        "payload_estimate": {"model": "per_station", "kb_per_station_per_day": 2.0,
                             "stations_per_sq_deg": 2.0, "overhead_kb": 0.5},
    })
    est = router.synthesize_payload_estimator(spec)
    one_day = est(bbox=[-82.0, 26.0, -81.0, 27.0], start_date="2026-07-01", end_date="2026-07-01")
    ten_day = est(bbox=[-82.0, 26.0, -81.0, 27.0], start_date="2026-07-01", end_date="2026-07-10")
    assert ten_day > one_day


def test_payload_estimator_tiled_counts_tiles():
    spec = SourceSpec.model_validate({
        "name": "m", "source_class": "m", "shape": "raster-cog",
        "endpoints": {"data": {"url": "http://x"}},
        "params": {"bbox": {"type": "bbox", "required": True}},
        "ingest": {"tile_deg2": 0.5, "mosaic": {}},
        "output": {"layer_type": "raster", "ext": "tif", "style": {"kind": "continuous"}},
        "cache": {"ttl_class": "static-30d"},
        "payload_estimate": {"model": "tiled", "mb_per_tile": 0.05, "tile_deg2": 0.5},
    })
    est = router.synthesize_payload_estimator(spec)
    small = est(bbox=[-100.0, 40.0, -99.8, 40.2])  # < 1 tile
    big = est(bbox=[-100.0, 40.0, -98.0, 42.0])    # 4 deg^2 -> 8 tiles
    assert big > small




def test_route_end_to_end_writes_cache_and_emits_layeruri(fake_s3, monkeypatch):
    import numpy as np
    import rasterio.transform as rtransform

    spec = _raster_spec()

    def _synthetic(s, p):
        n = 32
        arr = np.ones((n, n), dtype="float32")
        tf = rtransform.from_bounds(*p["bbox"], n, n)
        return arr, tf, "EPSG:4326"

    calls = {"n": 0}

    def _counting(s, p):
        calls["n"] += 1
        return _synthetic(s, p)

    monkeypatch.setattr(raster_cog, "fetch_source_array", _counting)

    args = {"bbox": [-117.5, 33.5, -116.5, 34.5], "variable": "fm100",
            "start_date": "2026-07-01", "end_date": "2026-07-03"}
    layer = router.route(spec, dict(args))
    assert isinstance(layer, LayerURI)
    assert layer.layer_type == "raster"
    assert layer.units == "Percent"
    assert layer.uri.startswith("s3://")
    assert "cache/static-30d/demo_raster/" in layer.uri
    assert layer.uri.endswith(".tif")
    assert calls["n"] == 1

    # Second identical call is a cache HIT -- no second fetch.
    layer2 = router.route(spec, dict(args))
    assert layer2.uri == layer.uri
    assert calls["n"] == 1  # executor NOT called again


def test_route_vector_source_class_in_uri(fake_s3, monkeypatch):
    from trid3nt.sources._router.executors import vector_ogr

    spec = SourceSpec.model_validate({
        "name": "fetch_demo_vector", "source_class": "demo_vector", "shape": "vector-fgb",
        "endpoints": {"data": {"url": "http://x/query"}},
        "params": {"bbox": {"type": "bbox", "required": True}},
        "ingest": {"access": "ogr", "ogr": {"driver": "ESRIJSON"}},
        "output": {"layer_type": "vector", "ext": "fgb", "style": {"kind": "reference"}},
        "cache": {"ttl_class": "semi-static-7d"},
        "payload_estimate": {"model": "per_feature", "kb_per_feature": 1.0},
    })
    monkeypatch.setattr(vector_ogr, "fetch_features", lambda s, p: [])  # honest-empty
    layer = router.route(spec, {"bbox": [-100.0, 40.0, -99.0, 41.0]})
    assert layer.layer_type == "vector"
    assert "cache/semi-static-7d/demo_vector/" in layer.uri
    assert layer.uri.endswith(".fgb")




@pytest.fixture()
def registered_spec():
    """PROMOTE a row-driven tool under its real name; restore registry after.

    Post-fold: registration promotes the row to a tier="general" tool UNDER the
    twin name (no env toggle, no ``__spec`` alias). Yields ``(spec, name)``.
    """
    saved = dict(SOURCE_ENTRIES)
    saved_specs = dict(registration._SPEC_REGISTRY)
    # fetch_demo_raster is a test-only name absent from the live registry; drop it
    # from the snapshot first so register_spec actually registers (idempotent skip).
    saved.pop("fetch_demo_raster", None)
    SOURCE_ENTRIES.clear()
    SOURCE_ENTRIES.update(saved)
    registration.clear_specs_for_tests()
    spec = _raster_spec()
    name = registration.register_spec(spec)
    try:
        yield spec, name
    finally:
        SOURCE_ENTRIES.clear()
        SOURCE_ENTRIES.update(saved)
        registration.clear_specs_for_tests()
        registration._SPEC_REGISTRY.update(saved_specs)


def test_promoted_tool_registered_under_twin_name_general(registered_spec):
    """The row is registered UNDER its real name at tier=general (default pool)."""
    spec, name = registered_spec
    assert name == "fetch_demo_raster"
    assert name in SOURCE_ENTRIES
    entry = SOURCE_ENTRIES[name]
    assert entry.metadata.tier == "general"          # NOT a template/alias
    assert entry.metadata.source_class == "demo_raster"
    assert entry.module.endswith("_router._promoted.fetch_demo_raster")
    assert set(registration.registered_spec_names()) >= {name}


def test_promoted_signature_synthesized_from_spec(registered_spec):
    """The promoted callable exposes the row's params (names + required set)."""
    import inspect

    spec, name = registered_spec
    sig = inspect.signature(SOURCE_ENTRIES[name].fn)
    kinds = {p.name: p for p in sig.parameters.values()}
    # every declared param is present; the twin's **_extra_ignored absorber too.
    assert {"bbox", "variable", "start_date", "end_date"} <= set(kinds)
    assert kinds["_extra_ignored"].kind is inspect.Parameter.VAR_KEYWORD
    # all four are required (no default) in the demo row.
    for pn in ("bbox", "variable", "start_date", "end_date"):
        assert kinds[pn].default is inspect.Parameter.empty


def test_promoted_tool_is_a_document_of_the_source_index_and_no_tool_of_the_tool_index(registered_spec):
    """A promoted row is found through find_sources: the source index holds it by name, the tool index never ranks it."""
    from trid3nt.assist.retrieval import _build_source_index
    from trid3nt_harness.tools.search.search_tools import search_tools as st

    spec, name = registered_spec
    snapshot = {name: SOURCE_ENTRIES[name]}
    assert name in _build_source_index(registry_snapshot=snapshot).tool_names
    assert name not in st._build_index(registry_snapshot=snapshot).tool_names


def test_promoted_tool_carries_a_docstring(registered_spec):
    """A docstring is always present (row.docstring when set, else synthesized)."""
    spec, name = registered_spec
    doc = SOURCE_ENTRIES[name].fn.__doc__
    assert doc and "fetch_demo_raster" in doc


def test_route_logs_the_ask_on_hit_and_miss(fake_s3, monkeypatch, caplog):
    """The fetch record is read off the log, and a cache hit runs no executor -
    so the ask is logged before the cache decision, on both paths."""
    import numpy as np
    import rasterio.transform as rtransform

    spec = _raster_spec()

    def _synthetic(s, p):
        n = 8
        arr = np.ones((n, n), dtype="float32")
        return arr, rtransform.from_bounds(*p["bbox"], n, n), "EPSG:4326"

    monkeypatch.setattr(raster_cog, "fetch_source_array", _synthetic)
    args = {"bbox": [-117.5, 33.5, -116.5, 34.5], "variable": "fm100",
            "start_date": "2026-07-01", "end_date": "2026-07-03"}
    with caplog.at_level("INFO", logger=router.logger.name):
        router.route(spec, dict(args))
        router.route(spec, dict(args))
    asks = [r.getMessage() for r in caplog.records
            if r.getMessage().startswith("fetch fetch_demo_raster ask=")]
    assert len(asks) == 2
    assert "'variable': 'fm100'" in asks[0]
