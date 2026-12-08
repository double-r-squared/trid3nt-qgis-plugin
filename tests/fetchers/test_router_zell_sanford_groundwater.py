"""The three Zell-Sanford groundwater fetchers.

Depth to water and transmissivity read the published rasters of the release archive, as published.
Saturated thickness is not published (it is T / K, and K is rebuilt from the release's zone maps and
calibrated values) and is still read from the staged object. Offline: the rows' identity, the envelope
and the honest encodings the rows CLAIM; the release reader itself is in test_router_release."""

from __future__ import annotations

import contextlib

import numpy as np
import pytest
import rasterio.transform as rtransform

from trid3nt.sources._router import router
from trid3nt.sources._router.errors import (
    RouterEmptyError,
    RouterInputError,
    RouterUpstreamError,
)
from trid3nt.sources._router.executors import raster_cog
from trid3nt.sources._router.router import (
    synthesize_metadata,
    synthesize_payload_estimator,
)
from trid3nt.sources._router.spec import compose_specs_from_tree
from trid3nt.sources._router.transport import staged as _staged

#: Story County, Iowa -- the live-acceptance AOI.
_BBOX = [-93.70, 41.86, -93.20, 42.21]
_STAGED_PREFIX = "s3://trid3nt-cache/staged/zell_sanford_groundwater/"

#: All three rows are the same shape over the same grid, so every structural
#: test runs against all three.
_NAMES = [
    "fetch_water_table_depth", "fetch_aquifer_thickness",
    "fetch_aquifer_transmissivity",
]
_PUBLISHED = ["fetch_water_table_depth", "fetch_aquifer_transmissivity"]
_PREFIX = {
    "fetch_water_table_depth": "WATER_TABLE",
    "fetch_aquifer_thickness": "AQUIFER_THICKNESS",
    "fetch_aquifer_transmissivity": "AQUIFER_TRANSMISSIVITY",
}


@pytest.fixture(scope="module")
def specs():
    tree = compose_specs_from_tree()
    return {n: tree[n] for n in _NAMES}


@pytest.fixture(params=_NAMES)
def spec(request, specs):
    return specs[request.param]


class _FakeSrc:
    """Minimal windowed-COG stand-in over a float32 NaN-nodata staged grid."""

    def __init__(self, arr, bbox=None):
        self._arr = arr
        self.nodata = float("nan")
        self.height, self.width = arr.shape
        self.crs = "EPSG:4326"
        self.transform = rtransform.from_bounds(
            *(bbox or _BBOX), self.width, self.height
        )

    def read(self, _band, window=None):
        r0 = int(getattr(window, "row_off", 0))
        c0 = int(getattr(window, "col_off", 0))
        h = int(getattr(window, "height", self.height))
        w = int(getattr(window, "width", self.width))
        return self._arr[r0:r0 + h, c0:c0 + w]

    def window_transform(self, window):
        return self.transform


def _patch_open(monkeypatch, arr, seen: dict | None = None, bbox=None):
    @contextlib.contextmanager
    def _fake_open(url, signed=None):
        if seen is not None:
            seen["url"] = url
        yield _FakeSrc(arr, bbox)

    monkeypatch.setattr(
        "trid3nt.sources._router.transport.open_windowed_cog", _fake_open
    )
    # Staged bucket/key -> url resolution happens (and refuses to fall back to
    # real AWS) BEFORE this open is reached, so every mocked read needs a
    # resolvable endpoint even though ``_fake_open`` never uses it.
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://minio.local:9000")




def test_spec_identity(spec):
    assert spec.name in _NAMES
    assert spec.shape == "raster-cog"
    assert spec.error_code_prefix == _PREFIX[spec.name]
    assert spec.input_error_suffix == "INPUT_INVALID"
    assert spec.empty_error_suffix == "EMPTY"
    assert spec.supports_global_query is False
    assert spec.cache.ttl_class == "static-30d"
    assert spec.normalize.units == (
        "m2/day" if spec.name == "fetch_aquifer_transmissivity" else "m"
    )
    assert spec.ingest["access"] == (
        "direct_window" if spec.name == "fetch_aquifer_thickness" else "release")


def test_quantity_names_the_actual_measurement(specs):
    """The emitted quantity must not blur the three: a DEPTH from the land
    surface down, a THICKNESS of saturated material below that, and the
    TRANSMISSIVITY (m2/day) their ratio and product relate them through."""
    assert specs["fetch_water_table_depth"].normalize.quantity == "water_table_depth"
    assert (specs["fetch_aquifer_thickness"].normalize.quantity
            == "aquifer_saturated_thickness")
    assert (specs["fetch_aquifer_transmissivity"].normalize.quantity
            == "aquifer_transmissivity")


def test_metadata_flags(spec):
    m = synthesize_metadata(spec)
    assert m.name == spec.name
    assert m.ttl_class == "static-30d"
    assert m.cacheable is True

    assert m.payload_mb_estimator_name == "estimate_payload_mb"


def test_payload_estimate_declared(spec):
    """The large-payload seam resolves a real per-area estimate, not a guess."""
    est = synthesize_payload_estimator(spec)
    story_county = est(bbox=_BBOX)
    conus = est(bbox=[-125.0, 24.0, -66.5, 50.0])
    assert 0.0 < story_county < 1.0
    assert conus > story_county
    assert spec.payload_estimate.model == "bbox_area"


def test_the_spec_declares_how_its_raster_is_drawn(spec):
    from trid3nt.render import presets

    row = spec.output.style
    assert presets.from_row(row).kind == "continuous"
    assert row["units"]


def test_the_three_products_are_distinguishable(specs):
    """Depth, thickness and transmissivity must not read as one field -- their
    ranges and their meanings differ (a wetness reading, a quantity, and a
    long-tailed flow-capacity field)."""
    products = [(specs[n].output.display_name, specs[n].output.style["units"])
                for n in _NAMES]
    assert len(set(products)) == len(products)


def test_every_layer_name_says_modelled(spec):
    """The tool name is a question class; the LAYER name is what a person reads.

    All three products are model output rather than survey or well data, and without
    this the router stamps the source class twice, which claims nothing."""
    assert spec.output.display_name is not None
    assert "modelled" in spec.output.display_name.lower()


def test_the_router_stamps_the_declared_layer_name(specs):
    """The row field is inert unless emission reads it."""
    layer = router.build_layer_uri(
        specs["fetch_aquifer_thickness"], {"bbox": _BBOX}, "s3://b/k.tif"
    )
    assert layer.name == "Surficial saturated thickness (modelled)"
    assert layer.name == specs["fetch_aquifer_thickness"].output.display_name


def test_a_spec_without_a_display_name_keeps_the_router_default():
    """The field is additive: every prior row must stamp exactly what it did."""
    from trid3nt.sources._router.spec import compose_specs_from_tree

    tree = compose_specs_from_tree()
    dem = tree["fetch_copernicus_dem"]
    assert dem.output.display_name is None
    layer = router.build_layer_uri(dem, {"bbox": _BBOX}, "s3://b/k.tif")
    assert layer.name == f"{dem.source_class} {dem.source_class}"


def test_each_grid_is_found_through_its_class(spec, class_routes_to_the_match):
    """A covered fetcher carries no corpus: its class is the door."""
    covered = {"fetch_water_table_depth": "groundwater level",
               "fetch_aquifer_thickness": "aquifer property",
               "fetch_aquifer_transmissivity": "aquifer property"}
    class_routes_to_the_match(covered[spec.name], spec.name)
def test_the_published_rows_name_one_release_archive_and_their_own_member(specs):
    rows = {n: specs[n].ingest["release"] for n in _PUBLISHED}
    depth, trans = rows["fetch_water_table_depth"], rows["fetch_aquifer_transmissivity"]
    assert depth["doi"] == trans["doi"] == "10.5066/P91LFFN1"
    assert depth["archive"] == trans["archive"] and len(depth["archive"]["sha256"]) == 64
    assert depth["member"].endswith("_dtw.tif") and trans["member"].endswith("_trans.tif")
    assert all("s3://" not in specs[n].endpoints["data"].url for n in _PUBLISHED)


def test_thickness_is_the_one_zell_sanford_row_still_read_from_a_staged_object(specs):
    spec = specs["fetch_aquifer_thickness"]
    assert spec.endpoints["data"].url.startswith(_STAGED_PREFIX)
    assert "url_by_param" not in spec.ingest


def test_the_staged_read_resolves_the_configured_endpoint(specs, monkeypatch):
    seen: dict = {}
    _patch_open(monkeypatch, np.full((4, 4), 12.0, dtype="float32"), seen)
    raster_cog._direct_window_to_array(specs["fetch_aquifer_thickness"], {"bbox": _BBOX})
    assert seen["url"].startswith("/vsis3/trid3nt-cache/staged/")


def test_missing_endpoint_raises_typed_config_error_not_empty(specs, monkeypatch):
    """A staged object is uploaded for its full declared coverage, so a failure
    to resolve it is a deployment defect, never 'no data for this AOI'."""
    spec = specs["fetch_aquifer_thickness"]
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("AWS_ENDPOINT_URL_S3", raising=False)
    with pytest.raises(RouterUpstreamError) as ei:
        raster_cog._direct_window_to_array(spec, {"bbox": _BBOX})
    assert ei.value.error_code == f"{_PREFIX[spec.name]}_UPSTREAM_ERROR"
    assert ei.value.retryable is True
    assert "STAGED_OBJECT_UNAVAILABLE" in str(ei.value)


def test_staged_404_raises_typed_config_error_not_empty(specs, monkeypatch):
    spec = specs["fetch_aquifer_thickness"]
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://minio.local:9000")
    from trid3nt.sources._router.transport.errors import TransportNotFound

    @contextlib.contextmanager
    def _fake_open_404(url, signed=None):
        raise TransportNotFound("simulated 404", status=404)
        yield  # pragma: no cover

    monkeypatch.setattr(
        "trid3nt.sources._router.transport.open_windowed_cog",
        _fake_open_404,
    )
    with pytest.raises(RouterUpstreamError) as ei:
        raster_cog._direct_window_to_array(spec, {"bbox": _BBOX})
    assert ei.value.error_code == f"{_PREFIX[spec.name]}_UPSTREAM_ERROR"
    assert "STAGED_OBJECT_UNAVAILABLE" in str(ei.value)


def test_staged_uri_resolves_against_the_configured_endpoint(monkeypatch):
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://minio.local:9000/")
    monkeypatch.delenv("AWS_ENDPOINT_URL_S3", raising=False)
    assert _staged.staged_object_url("s3://buck/a/b.tif") == "http://minio.local:9000/buck/a/b.tif"


def test_a_staged_object_is_read_signed_never_anonymously(monkeypatch):
    """The buckets are private: an anonymous /vsicurl/ read of a staged object is refused 403."""
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://minio.local:9000/")
    monkeypatch.delenv("AWS_ENDPOINT_URL_S3", raising=False)
    path, config = _staged.staged_gdal("s3://buck/a/b.tif")
    assert path == "/vsis3/buck/a/b.tif"
    assert config == {"AWS_S3_ENDPOINT": "minio.local:9000", "AWS_HTTPS": "NO",
                      "AWS_VIRTUAL_HOSTING": "FALSE"}


def test_staged_uri_raises_when_no_endpoint_override(monkeypatch):
    """No real-AWS fallback: an unset endpoint is a deployment misconfiguration, never a valid target."""
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("AWS_ENDPOINT_URL_S3", raising=False)
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    with pytest.raises(_staged.StagedEndpointNotConfigured):
        _staged.staged_object_url("s3://buck/a/b.tif")


def test_staged_uri_without_a_key_is_refused():
    with pytest.raises(ValueError):
        _staged.staged_object_url("s3://bucketonly")




@pytest.mark.parametrize("label,bbox", [
    ("Oahu, Hawaii", [-158.3, 21.2, -157.6, 21.8]),
    ("Anchorage, Alaska", [-150.1, 61.0, -149.5, 61.4]),
    ("San Juan, Puerto Rico", [-66.2, 18.3, -65.9, 18.5]),
])
def test_outside_conus_is_refused_naming_the_coverage_limit(spec, label, bbox):
    with pytest.raises(RouterInputError) as ei:
        router.route(spec, {"bbox": bbox})
    assert ei.value.error_code == f"{_PREFIX[spec.name]}_INPUT_INVALID"
    assert "CONUS" in str(ei.value)


def test_envelope_is_the_staged_grids_own_bounds(spec):
    """Read off the staged objects, which share one grid. Borrowing the generic
    CONUS_LAND envelope (the Census conterminous US) would false-refuse AOIs this
    grid covers."""
    assert tuple(spec.gates.conus_bbox) == (
        -127.873333, 23.235556, -65.362222, 51.546667,
    )
    # Strictly wider than the generic envelope on the south and west sides --
    # otherwise declaring a per-spec box bought nothing.
    assert spec.gates.conus_bbox[1] < router.CONUS_LAND[1]
    assert spec.gates.conus_bbox[0] < router.CONUS_LAND[0]


def test_key_west_passes_the_gate_and_fails_honestly_on_the_read(specs, monkeypatch):
    """A point inside the staged envelope but off the model's active domain.

    The cheap pre-fetch gate must NOT refuse it; the READ is where it honestly
    reports no coverage."""
    spec = specs["fetch_aquifer_thickness"]
    key_west = [-81.85, 24.53, -81.75, 24.60]
    router._apply_gates(spec, {"bbox": key_west})  # must not raise
    _patch_open(monkeypatch, np.full((4, 4), np.nan, dtype="float32"), bbox=key_west)
    with pytest.raises(RouterEmptyError) as ei:
        raster_cog._direct_window_to_array(spec, {"bbox": key_west})
    assert ei.value.error_code == f"{_PREFIX[spec.name]}_EMPTY"




def test_off_domain_window_raises_empty_not_a_fabricated_layer(specs, monkeypatch):
    """Open ocean, the Gulf and the Great Lakes are nodata on this grid (unlike
    reitz_2017 recharge, which stamps inland water a finite 0.0). Live-proven:
    a mid-Lake-Michigan window is 0/8100 finite on both objects."""
    spec = specs["fetch_aquifer_thickness"]
    _patch_open(monkeypatch, np.full((4, 4), np.nan, dtype="float32"))
    with pytest.raises(RouterEmptyError) as ei:
        raster_cog._direct_window_to_array(spec, {"bbox": _BBOX})
    assert ei.value.error_code == f"{_PREFIX[spec.name]}_EMPTY"


def test_partially_valid_window_is_not_gated(specs, monkeypatch):
    spec = specs["fetch_aquifer_thickness"]
    arr = np.full((4, 4), np.nan, dtype="float32")
    arr[2, 2] = 17.0
    _patch_open(monkeypatch, arr)
    out, _tf, _crs = raster_cog._direct_window_to_array(spec, {"bbox": _BBOX})
    assert np.nanmax(out) == pytest.approx(17.0)


def test_values_pass_through_unscaled(specs, monkeypatch):
    """The staged COG is already metres; the read must not rescale it."""
    spec = specs["fetch_aquifer_thickness"]
    _patch_open(monkeypatch, np.full((4, 4), 93.09, dtype="float32"))
    out, _tf, _crs = raster_cog._direct_window_to_array(spec, {"bbox": _BBOX})
    assert np.allclose(out, 93.09)


def test_published_negative_values_survive_the_read_unclamped_and_unmasked(specs, monkeypatch, tmp_path):
    """Where the simulated water table stands ABOVE land surface, depth is negative; a clamp would erase the
    discharge areas. The release's own odd cells are read as shipped: the row masks nothing at rest."""
    import rasterio

    from trid3nt.sources._router.executors import release

    path = tmp_path / "dtw.tif"
    arr = np.array([[-0.231, -2.264], [5.02, -79288.5]], dtype="float32")
    with rasterio.open(path, "w", driver="GTiff", width=2, height=2, count=1, dtype="float32", crs="EPSG:4326",
                       transform=rtransform.from_bounds(*_BBOX, 2, 2), nodata=-99999.0) as dst:
        dst.write(arr, 1)
    monkeypatch.setattr(release, "member_path", lambda spec, row, member: path)
    spec = specs["fetch_water_table_depth"]
    out, _tf, _crs = release.read(spec, {"bbox": _BBOX})
    assert np.array_equal(out, arr)


def test_depth_states_its_extent_on_the_row_and_its_limits_in_the_caveats(specs):
    """Where it reaches is the row's sentence; what the number MEANS there is
    the caveats'."""
    spec = specs["fetch_water_table_depth"]
    (row,) = spec.coverage
    lons = [lon for ring in row.extent.rings for lon, _lat in ring]
    lats = [lat for ring in row.extent.rings for _lon, lat in ring]
    assert (min(lons), min(lats), max(lons), max(lats)) == tuple(
        spec.gates.conus_bbox)
    joined = " ".join(spec.caveats).lower()
    assert "conus only" not in joined
    assert "negative" in joined            # discharge areas, not an error
    assert "saturates" in joined           # clipped at the prescribed model bottom
    assert "simulated" in joined and "not measured" in joined
    assert "38,316" in joined              # the calibration fit, stated concretely


def test_thickness_caveats_refuse_to_overclaim(specs):
    """The derived thickness is the MODELLED system's, over a PRESCRIBED bottom.

    It is not a mapped or drilled aquifer thickness, so the caveats say so and carry
    the independent cross-check that showed it reading systematically high."""
    joined = " ".join(specs["fetch_aquifer_thickness"].caveats).lower()
    assert "not a mapped aquifer thickness" in joined
    assert "prescribed" in joined
    assert "bdticm" in joined              # the independent cross-check
    assert "ogallala" in joined            # named confined aquifers excluded
    assert "b = t / k" in joined           # the derivation is disclosed


def test_thickness_docstring_leads_with_the_limit(specs):
    """A reader who stops after the first screen must still learn that the base
    is a modelling choice."""
    doc = specs["fetch_aquifer_thickness"].docstring.lower()
    assert "read this first" in doc
    assert "prescribed" in doc


def test_depth_and_thickness_declare_one_shared_grid(specs):
    """All three are faces of one model solution; a divergent envelope would let
    one answer where another refuses."""
    a, b, c = (specs[n] for n in _NAMES)
    assert a.gates.conus_bbox == b.gates.conus_bbox == c.gates.conus_bbox
    assert (a.payload_estimate.mb_per_sq_deg == b.payload_estimate.mb_per_sq_deg
            == c.payload_estimate.mb_per_sq_deg)


def test_transmissivity_caveats_state_the_west_east_contrast(specs):
    """The paper's headline regional finding must be stated, and stated on the
    MEDIAN -- the mean reads backwards because a handful of western alluvial
    basins run past 100,000 m2/day."""
    spec = specs["fetch_aquifer_transmissivity"]
    (row,) = spec.coverage
    lons = [lon for ring in row.extent.rings for lon, _lat in ring]
    lats = [lat for ring in row.extent.rings for _lon, lat in ring]
    assert (min(lons), min(lats), max(lons), max(lats)) == tuple(
        spec.gates.conus_bbox)
    joined = " ".join(spec.caveats).lower()
    assert "conus only" not in joined
    assert "lower in the west" in joined
    assert "median" in joined and "mean" in joined
    assert "t = k x b" in joined or "t = k * b" in joined


def test_transmissivity_units_and_quantity_are_its_own(specs):
    """The whole reason this got its own row: quantity/units must never be
    borrowed from the thickness row (a m2/day value stamped as metres of
    saturated thickness would be a fabricated layer)."""
    t = specs["fetch_aquifer_transmissivity"]
    assert t.normalize.units == "m2/day"
    assert t.normalize.quantity == "aquifer_transmissivity"
    b = specs["fetch_aquifer_thickness"]
    assert t.normalize.units != b.normalize.units
    assert t.normalize.quantity != b.normalize.quantity
