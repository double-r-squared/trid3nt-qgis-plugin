"""``usgs.conus_groundwater_recharge``: two published recharge grids, each read as published from its release.

Offline: the row identity, the per-source release and units, the region gate, the nodata honesty of each
source, and the encodings the caveats CLAIM. The release reader itself is in test_router_release."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
import rasterio.transform as rtransform

from trid3nt.sources._router import router
from trid3nt.sources._router.errors import RouterEmptyError, RouterInputError
from trid3nt.sources._router.executors import release
from trid3nt.sources._router.router import (
    synthesize_metadata,
    synthesize_payload_estimator,
)
from trid3nt.sources._router.spec import compose_specs_from_tree

#: Story County, Iowa -- the live-acceptance AOI.
_BBOX = [-93.70, 41.86, -93.20, 42.21]


@pytest.fixture(scope="module")
def spec():
    return compose_specs_from_tree()["usgs.conus_groundwater_recharge"]


@pytest.fixture
def published(monkeypatch, tmp_path):
    """``serve(array, nodata)`` makes the member every release of the row reads a raster over the AOI."""
    def serve(arr, nodata=-3.4028230607370965e+38):
        path = tmp_path / "member.tif"
        with rasterio.open(path, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0], count=1,
                           dtype="float32", crs="EPSG:4326", nodata=nodata,
                           transform=rtransform.from_bounds(*_BBOX, arr.shape[1], arr.shape[0])) as dst:
            dst.write(np.where(np.isnan(arr), nodata, arr).astype("float32"), 1)
        monkeypatch.setattr(release, "member_path", lambda spec, row, member: path)
    return serve


def test_spec_identity(spec):
    assert spec.name == "usgs.conus_groundwater_recharge"
    assert spec.shape == "raster-cog"
    assert spec.error_code_prefix == "RECHARGE"
    assert spec.input_error_suffix == "INPUT_INVALID"
    assert spec.empty_error_suffix == "EMPTY"
    assert spec.supports_global_query is False
    assert spec.cache.ttl_class == "static-30d"
    assert spec.normalize.units_by_param["map"] == {"reitz_2017": "m/yr", "wolock_2003": "mm/yr"}
    assert spec.normalize.quantity == "groundwater_recharge"
    assert spec.ingest["access"] == "release"


def test_metadata_flags(spec):
    m = synthesize_metadata(spec)
    assert m.name == "usgs.conus_groundwater_recharge"
    assert m.source_class == "groundwater_recharge"
    assert m.ttl_class == "static-30d"
    assert m.cacheable is True

    assert m.payload_mb_estimator_name == "estimate_payload_mb"


def test_payload_estimate_declared(spec):
    """The large-payload seam resolves a real per-area estimate, not a guess."""
    est = synthesize_payload_estimator(spec)
    story_county = est(bbox=_BBOX)
    conus = est(bbox=[-125.0, 24.0, -66.5, 50.0])
    assert 0.0 < story_county < 1.0          # a county window is trivially small
    assert conus > story_county              # and it scales with area
    assert spec.payload_estimate.model == "bbox_area"


def test_the_spec_declares_how_its_raster_is_drawn(spec):
    """A row nobody declared renders on the bare default, saying nothing about
    a modelled recharge field."""
    from trid3nt.render import presets

    row = spec.output.style
    assert presets.from_row(row).kind == "continuous"
    assert row["units"]


def test_the_recharge_grid_is_found_through_its_class(class_routes_to_the_match):
    """A covered fetcher carries no corpus: its class is the door."""
    class_routes_to_the_match("aquifer property", "usgs.conus_groundwater_recharge")
def test_each_source_reads_its_own_published_release_in_the_units_the_publisher_states(spec):
    rows = spec.ingest["release"]["by_param"]["map"]
    assert set(rows) == {"reitz_2017", "wolock_2003"}
    assert rows["reitz_2017"]["doi"] == "10.5066/F7PN93P0" and rows["wolock_2003"]["doi"] == "10.5066/P9FSSVF3"
    assert rows["reitz_2017"]["archive"]["sha256"] != rows["wolock_2003"]["archive"]["sha256"]
    for row in rows.values():
        assert row["archive"]["url"].startswith("https://") and "s3://" not in str(row)
    # An ESRI grid is read with the info table beside it; the shipped metadata rides the sidecar.
    assert rows["wolock_2003"]["with"] == ["info"] and rows["wolock_2003"]["metadata"]


@pytest.mark.parametrize("source,units", [("reitz_2017", "m/yr"), ("wolock_2003", "mm/yr")])
def test_the_layer_states_the_publishers_unit_per_source(spec, source, units):
    layer = router.build_layer_uri(spec, {"bbox": _BBOX, "source": source}, "s3://b/k.tif")
    assert layer.units == units
    assert layer.style["units"] == units


def test_the_unit_the_reitz_grid_publishes_converts_where_a_model_reads_it():
    from trid3nt.inputs.temporal import convert_units

    assert convert_units(1.0, "m/yr", "mm/day") == pytest.approx(1000.0 / 365.25)
    assert convert_units(365.25, "m/yr", "m/day") == pytest.approx(1.0)


@pytest.mark.parametrize("label,bbox", [
    ("Oahu, Hawaii", [-158.3, 21.2, -157.6, 21.8]),
    ("Anchorage, Alaska", [-150.1, 61.0, -149.5, 61.4]),
    ("San Juan, Puerto Rico", [-66.2, 18.3, -65.9, 18.5]),
])
def test_outside_conus_is_refused_naming_the_coverage_limit(spec, label, bbox):
    """Both grids stop at the CONUS border; an AOI beyond it never gets a layer."""
    with pytest.raises(RouterInputError) as ei:
        router.route(spec, {"bbox": bbox})
    assert ei.value.error_code == "RECHARGE_INPUT_INVALID"
    assert "CONUS" in str(ei.value)


def _read(spec, source):
    params = {"bbox": _BBOX, "source": source}
    return release.read(spec, params)


def test_all_nodata_window_raises_empty_not_a_fabricated_layer(spec, published):
    """A window wholly off both grids' land extent (open ocean) reads as honest no-coverage."""
    published(np.full((4, 4), np.nan, dtype="float32"))
    with pytest.raises(RouterEmptyError) as ei:
        _read(spec, "reitz_2017")
    assert ei.value.error_code == "RECHARGE_EMPTY"


def test_lake_michigan_reitz2017_serves_zero_not_an_error(spec, published):
    """reitz_2017 (the default source) encodes inland water as a FINITE 0.0, not a nodata sentinel."""
    published(np.zeros((4, 4), dtype="float32"))
    out, _tf, _crs = _read(spec, "reitz_2017")
    assert np.all(out == 0.0) and np.isfinite(out).all()


def test_lake_michigan_wolock2003_raises_empty(spec, published):
    """wolock_2003 encodes inland water as nodata: the same AOI raises RECHARGE_EMPTY on this source."""
    published(np.full((4, 4), np.nan, dtype="float32"), nodata=-32768.0)
    with pytest.raises(RouterEmptyError) as ei:
        _read(spec, "wolock_2003")
    assert ei.value.error_code == "RECHARGE_EMPTY"


def test_partially_valid_window_is_not_gated(spec, published):
    arr = np.full((4, 4), np.nan, dtype="float32")
    arr[2, 2] = 0.167
    published(arr)
    out, _tf, _crs = _read(spec, "reitz_2017")
    assert np.nanmax(out) == pytest.approx(0.167)


def test_values_pass_through_unscaled(spec, published):
    """Reitz publishes metres per year: the read hands back the published number, not a millimetre rescale."""
    published(np.full((4, 4), 0.1667, dtype="float32"))
    out, _tf, _crs = _read(spec, "reitz_2017")
    assert np.allclose(out, 0.1667)


def test_the_row_states_the_limit_and_the_caveats_the_source_disagreement(spec):
    """Coverage is the ROW's to state; the caveats carry only what the row
    cannot -- which of the two staged grids disagrees with which, and why."""
    (row,) = spec.coverage
    lons = [lon for ring in row.extent.rings for lon, _lat in ring]
    lats = [lat for ring in row.extent.rings for _lon, lat in ring]
    assert (min(lons), min(lats), max(lons), max(lats)) == tuple(
        spec.gates.conus_bbox)
    joined = " ".join(spec.caveats).lower()
    assert "conus only" not in joined
    assert "irrigation" in joined
    assert "independent" in joined


def test_caveats_state_the_true_inland_water_split(spec):
    """B1: the caveat must state the TRUTH (0.0 on reitz_2017, NaN on
    wolock_2003), not the false 'Great Lakes always raises EMPTY' claim."""
    joined = " ".join(spec.caveats).lower()
    assert "0.0" in joined and "nan" in joined
    assert "reitz_2017" in joined and "wolock_2003" in joined


def test_key_west_is_inside_the_specs_own_conus_envelope(spec):
    """Key West (24.55N) is south of the generic gridmet gate (25.05) but north
    of the Reitz grid's real southern edge (24.0625) -- the row's own
    conus_bbox must not false-refuse it."""
    key_west_bbox = [-81.85, 24.53, -81.75, 24.60]
    router._apply_gates(spec, {"bbox": key_west_bbox})  # must not raise


def test_hawaii_alaska_puerto_rico_still_refused_under_the_spec_envelope(spec):
    """The widened envelope must still exclude AK/HI/PR."""
    for bbox in (
        [-158.3, 21.2, -157.6, 21.8],   # Oahu
        [-150.1, 61.0, -149.5, 61.4],   # Anchorage
        [-66.2, 18.3, -65.9, 18.5],     # San Juan
    ):
        with pytest.raises(RouterInputError) as ei:
            router._apply_gates(spec, {"bbox": bbox})
        assert ei.value.error_code == "RECHARGE_INPUT_INVALID"
