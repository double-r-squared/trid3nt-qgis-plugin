"""What a layer keeps of its source and what it measures of itself, written from the 2026-12-07 metadata rulings.

The sidecar holds what the source returned, verbatim, beside the cached data and survives a cache hit; coverage, resolution,
extent and CRS are measured off the data of every fetched and derived raster; the reader hands back the sidecar and the item behind a point.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from rasterio.crs import CRS
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from trid3nt.cog import array_to_cog_bytes
from trid3nt.sources import cache, metadata

_ITEM = {"id": "tile-1", "properties": {"datetime": "2020-01-01T00:00:00Z", "vendor:field": [1, {"x": None}]},
         "assets": {"data": {"href": "https://example.invalid/tile-1.tif"}}}
_FOOTPRINT = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}


def _metadata(name="m"):
    return SimpleNamespace(name=name, ttl_class="static-30d", source_class="demo", cacheable=True)


def _read(params, recorded):
    recorder = cache.ProvenanceRecorder()
    calls = []

    def fetch():
        calls.append(1)
        cache.record_item_metadata(*recorded)
        return b"data"

    return cache.read_through(_metadata(), params, "tif", fetch, provenance=recorder), calls


def test_the_items_a_read_used_are_written_beside_the_data_verbatim_and_replayed_on_a_hit(fake_s3):
    first, calls = _read({"bbox": [0, 0, 1, 1]}, ([_ITEM], [_footprint_geometry()]))
    again, calls2 = _read({"bbox": [0, 0, 1, 1]}, ([_ITEM], [_footprint_geometry()]))
    assert first.hit is False and again.hit is True and calls == [1] and calls2 == []
    assert first.metadata_uri == again.metadata_uri and first.metadata_uri.endswith(".provenance.json")
    stored = json.loads(fake_s3.store[first.metadata_uri.split("/", 3)[3]])
    assert stored["items"] == [_ITEM]
    assert again.provenance["items"] == [_ITEM] and again.provenance["footprints"] == stored["footprints"]


def test_a_read_that_recorded_nothing_points_at_no_sidecar_and_still_hits(fake_s3):
    def read():
        return cache.read_through(_metadata(), {"a": 1}, "tif", lambda: b"x", provenance=cache.ProvenanceRecorder())

    first, again = read(), read()
    assert first.metadata_uri is None and again.hit is True and again.metadata_uri is None


def test_an_object_cached_before_the_sidecar_existed_is_a_miss(fake_s3):
    first, _ = _read({"a": 2}, ([_ITEM], [_footprint_geometry()]))
    del fake_s3.store[first.metadata_uri.split("/", 3)[3]]
    again, calls = _read({"a": 2}, ([_ITEM], [_footprint_geometry()]))
    assert again.hit is False and calls == [1]


def test_the_reader_returns_the_sidecar_and_the_item_behind_a_point(fake_s3):
    other = {"id": "tile-2"}
    far = _footprint_geometry(10, 10)
    result, _ = _read({"a": 3}, ([_ITEM, other], [_footprint_geometry(), far]))
    layer = SimpleNamespace(metadata_uri=result.metadata_uri)
    assert metadata.sidecar(layer)["items"] == [_ITEM, other]
    assert metadata.item_at(layer, 0.5, 0.5) == [_ITEM]
    assert metadata.item_at(layer, 10.5, 10.5) == [other]
    assert metadata.item_at(layer, 5.0, 5.0) == []
    assert metadata.sidecar(SimpleNamespace(metadata_uri=None)) is None


def _footprint_geometry(x=0.0, y=0.0):
    from shapely.geometry import box

    return box(x, y, x + 1, y + 1)


def _cog(values, transform=from_origin(0.0, 1.0, 0.25, 0.25), crs="EPSG:4326", nodata=float("nan")):
    return array_to_cog_bytes(values, transform, crs, nodata=nodata)


def test_a_fetched_raster_states_what_its_bytes_measure():
    from trid3nt_contracts.execution import LayerURI

    from trid3nt.routines._raster_layers import measured

    values = np.full((4, 4), 2.0, dtype="float32")
    values[:2] = np.nan
    layer = LayerURI(layer_id="x", name="x", layer_type="raster", uri="s3://b/k.tif", bbox=(9, 9, 9, 9))
    out = measured(layer, _cog(values), aoi=(0.0, 0.0, 1.0, 1.0))
    assert out.coverage_fraction == pytest.approx(0.5)
    assert out.resolution_m == pytest.approx(0.25 * 111_320.0, rel=1e-3)
    assert out.bbox == pytest.approx((0.0, 0.0, 1.0, 1.0))
    assert out.crs_authid == "EPSG:4326"
    # Coverage is over the ASKED area: an AOI twice the grid leaves the half beyond it unheld.
    wide = measured(layer, _cog(np.full((4, 4), 2.0, dtype="float32")), aoi=(0.0, 0.0, 2.0, 1.0))
    assert wide.coverage_fraction == pytest.approx(0.5)
    kept = measured(layer, _cog(values), extent=False)
    assert kept.bbox == (9, 9, 9, 9)


def test_a_metric_grid_reports_its_cell_in_metres():
    from trid3nt.routines._raster_layers import measures

    found = measures(np.ones((3, 3)), CRS.from_epsg(32616), from_origin(500000.0, 3000000.0, 30.0, 30.0))
    assert found["resolution_m"] == 30.0 and found["crs_authid"] == "EPSG:32616" and found["coverage_fraction"] == 1.0


def test_a_derived_merge_layer_measures_itself(fake_s3, monkeypatch):
    from trid3nt.routines import merge_surfaces

    transform = from_origin(0.0, 1.0, 0.25, 0.25)
    values = np.full((4, 4), 5.0, dtype="float32")
    values[3] = np.nan
    won = np.zeros((4, 4), dtype="uint8")
    grid = merge_surfaces.Laid(values=values, won=won, crs=CRS.from_epsg(4326), transform=transform,
                               labels=["a"], unreached=np.zeros((4, 4), dtype=bool), within=np.ones((4, 4), dtype=bool))
    layer = merge_surfaces.published(grid, frame="NAVD88", name="merged", notes=[])
    assert layer.coverage_fraction == pytest.approx(0.75)
    assert layer.resolution_m == pytest.approx(0.25 * 111_320.0, rel=1e-3)
    assert layer.bbox == pytest.approx((0.0, 0.0, 1.0, 1.0)) and layer.crs_authid == "EPSG:4326"


def test_no_result_model_subclass_of_the_layer_remains():
    from trid3nt_contracts import execution

    assert not hasattr(execution, "LAYER_RESULT_MODELS")
    assert not [n for n, v in vars(execution).items() if isinstance(v, type) and v is not execution.LayerURI
                and issubclass(v, execution.LayerURI)]
