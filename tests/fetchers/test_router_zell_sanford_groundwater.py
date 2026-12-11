"""The two Zell-Sanford groundwater fetchers.

Depth to water and transmissivity read the published rasters of the release archive, as published.
Saturated thickness is not published and has no row. Offline: the rows' identity, the envelope
and the honest encodings the rows CLAIM; the release reader itself is in test_router_release."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio.transform as rtransform

from trid3nt.sources._router import router
from trid3nt.sources._router.errors import RouterInputError
from trid3nt.sources._router.router import (
    synthesize_metadata,
    synthesize_payload_estimator,
)
from trid3nt.sources._router.spec import compose_specs_from_tree

#: Story County, Iowa -- the live-acceptance AOI.
_BBOX = [-93.70, 41.86, -93.20, 42.21]

#: Both rows are the same shape over the same grid, so every structural
#: test runs against both.
_NAMES = ["usgs.conus_surficial_groundwater.water_table_depth", "usgs.conus_surficial_groundwater.transmissivity"]
_PUBLISHED = _NAMES
_PREFIX = {
    "usgs.conus_surficial_groundwater.water_table_depth": "WATER_TABLE",
    "usgs.conus_surficial_groundwater.transmissivity": "AQUIFER_TRANSMISSIVITY",
}


@pytest.fixture(scope="module")
def specs():
    tree = compose_specs_from_tree()
    return {n: tree[n] for n in _NAMES}


@pytest.fixture(params=_NAMES)
def spec(request, specs):
    return specs[request.param]


def test_spec_identity(spec):
    assert spec.name in _NAMES
    assert spec.shape == "raster-cog"
    assert spec.error_code_prefix == _PREFIX[spec.name]
    assert spec.input_error_suffix == "INPUT_INVALID"
    assert spec.empty_error_suffix == "EMPTY"
    assert spec.supports_global_query is False
    assert spec.cache.ttl_class == "static-30d"
    assert spec.normalize.units == (
        "m2/day" if spec.name == "usgs.conus_surficial_groundwater.transmissivity" else "m"
    )
    assert spec.ingest["access"] == "release"


def test_quantity_names_the_actual_measurement(specs):
    """The emitted quantity must not blur the two: a DEPTH from the land surface down and the
    TRANSMISSIVITY (m2/day)."""
    assert specs["usgs.conus_surficial_groundwater.water_table_depth"].normalize.quantity == "water_table_depth"
    assert (specs["usgs.conus_surficial_groundwater.transmissivity"].normalize.quantity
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


def test_the_two_products_are_distinguishable(specs):
    """Depth and transmissivity must not read as one field -- a wetness reading and a
    long-tailed flow-capacity field."""
    products = [(specs[n].output.display_name, specs[n].output.style["units"])
                for n in _NAMES]
    assert len(set(products)) == len(products)


def test_every_layer_name_says_modelled(spec):
    """The tool name is a question class; the LAYER name is what a person reads.

    Both products are model output rather than survey or well data, and without
    this the router stamps the source class twice, which claims nothing."""
    assert spec.output.display_name is not None
    assert "modelled" in spec.output.display_name.lower()


def test_a_spec_without_a_display_name_keeps_the_router_default():
    """The field is additive: every prior row must stamp exactly what it did."""
    from trid3nt.sources._router.spec import compose_specs_from_tree

    tree = compose_specs_from_tree()
    dem = tree["copernicus.cop_dem_glo_30"]
    assert dem.output.display_name is None
    layer = router.build_layer_uri(dem, {"bbox": _BBOX}, "s3://b/k.tif")
    assert layer.name == f"{dem.source_class} {dem.source_class}"


def test_each_grid_is_found_through_its_class(spec, class_routes_to_the_match):
    """A covered fetcher carries no corpus: its class is the door."""
    covered = {"usgs.conus_surficial_groundwater.water_table_depth": "groundwater level",
               "usgs.conus_surficial_groundwater.transmissivity": "aquifer property"}
    class_routes_to_the_match(covered[spec.name], spec.name)
def test_the_published_rows_name_one_release_archive_and_their_own_member(specs):
    rows = {n: specs[n].ingest["release"] for n in _PUBLISHED}
    depth, trans = rows["usgs.conus_surficial_groundwater.water_table_depth"], rows["usgs.conus_surficial_groundwater.transmissivity"]
    assert depth["doi"] == trans["doi"] == "10.5066/P91LFFN1"
    assert depth["archive"] == trans["archive"] and len(depth["archive"]["sha256"]) == 64
    assert depth["member"].endswith("_dtw.tif") and trans["member"].endswith("_trans.tif")
    assert all("s3://" not in specs[n].endpoints["data"].url for n in _PUBLISHED)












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


def test_envelope_is_the_release_grids_own_bounds(spec):
    """Read off the release rasters, which share one grid. Borrowing the generic
    CONUS_LAND envelope (the Census conterminous US) would false-refuse AOIs this
    grid covers."""
    assert tuple(spec.gates.conus_bbox) == (
        -127.873333, 23.235556, -65.362222, 51.546667,
    )
    # Strictly wider than the generic envelope on the south and west sides --
    # otherwise declaring a per-spec box bought nothing.
    assert spec.gates.conus_bbox[1] < router.CONUS_LAND[1]
    assert spec.gates.conus_bbox[0] < router.CONUS_LAND[0]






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
    spec = specs["usgs.conus_surficial_groundwater.water_table_depth"]
    out, _tf, _crs = release.read(spec, {"bbox": _BBOX})
    assert np.array_equal(out, arr)


def test_depth_states_its_extent_on_the_row_and_its_limits_in_the_caveats(specs):
    """Where it reaches is the row's sentence; what the number MEANS there is
    the caveats'."""
    spec = specs["usgs.conus_surficial_groundwater.water_table_depth"]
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




def test_depth_and_transmissivity_declare_one_shared_grid(specs):
    """Both are faces of one model solution; a divergent envelope would let
    one answer where another refuses."""
    a, b = (specs[n] for n in _NAMES)
    assert a.gates.conus_bbox == b.gates.conus_bbox
    assert a.payload_estimate.mb_per_sq_deg == b.payload_estimate.mb_per_sq_deg


def test_transmissivity_caveats_state_the_west_east_contrast(specs):
    """The paper's headline regional finding must be stated, and stated on the
    MEDIAN -- the mean reads backwards because a handful of western alluvial
    basins run past 100,000 m2/day."""
    spec = specs["usgs.conus_surficial_groundwater.transmissivity"]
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
    borrowed from the depth row (a m2/day value stamped as metres of
    depth would be a fabricated layer)."""
    t = specs["usgs.conus_surficial_groundwater.transmissivity"]
    assert t.normalize.units == "m2/day"
    assert t.normalize.quantity == "aquifer_transmissivity"
    d = specs["usgs.conus_surficial_groundwater.water_table_depth"]
    assert t.normalize.units != d.normalize.units
    assert t.normalize.quantity != d.normalize.quantity
