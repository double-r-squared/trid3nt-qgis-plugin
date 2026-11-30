"""The one display interface: backends, the fetch door's hand-off, and the case's view images."""

import struct

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from trid3nt.render import display
from trid3nt.store import objects as storage


class _Recorder:
    def __init__(self):
        self.seen = []

    def fetched(self, spec, params, layer, *, visualize, purpose):
        self.seen.append((spec, layer, purpose))


@pytest.fixture
def backends(monkeypatch):
    monkeypatch.setattr(display, "_BACKENDS", {})
    return display._BACKENDS


def _png_size(png: bytes) -> tuple[int, int]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


def _raster(path, side=2):
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", height=side, width=side, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(0, side, 1, 1)) as out:
        out.write(np.arange(side * side, dtype="float32").reshape(side, side), 1)


def test_matplotlib_is_the_default_backend_and_a_host_adds_its_own(backends):
    assert list(display.backends()) == ["matplotlib"]
    display.register_backend("map", _Recorder())
    assert list(display.backends()) == ["matplotlib", "map"]


def test_fetched_reaches_a_backend_when_the_setting_is_on(backends, user_settings):
    recorder = _Recorder()
    display.register_backend("map", recorder)
    display.fetched("spec", {}, "layer", visualize=None, purpose="bed")
    assert recorder.seen == [("spec", "layer", "bed")]
    user_settings(DISPLAY_FETCHED=False)
    display.fetched("spec", {}, "layer", visualize=None, purpose="bed")
    assert len(recorder.seen) == 1


def test_fetched_with_no_backend_that_takes_it_reads_nothing(backends, monkeypatch):
    from trid3nt.settings import reader

    monkeypatch.setattr(reader, "setting", lambda name: pytest.fail("the setting was read"))
    display.fetched("spec", {}, "layer", visualize=None, purpose=None)


def test_a_failing_backend_never_fails_the_fetch(backends):
    class _Broken:
        def fetched(self, *args, **kwargs):
            raise RuntimeError("map gone")

    display.register_backend("map", _Broken())
    display.fetched("spec", {}, "layer", visualize=None, purpose=None)


def test_a_run_display_writes_its_png_under_the_run_and_replaces_it(tmp_path, backends):
    _raster(tmp_path / "runs" / "RUN" / "depth.tif")
    row = {"layer_type": "raster", "uri": "s3://runs/RUN/depth.tif", "layer_id": "depth", "name": "Depth"}
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        assert display.show(row, root=tmp_path, run_id="RUN") == []
        target = tmp_path / "runs" / "RUN" / "views" / "depth.png"
        first = target.read_bytes()
        assert _png_size(first)[0] <= 800 and _png_size(first)[1] <= 600
        display.show({**row, "style": {"kind": "continuous", "ramp": "gray"}}, root=tmp_path, run_id="RUN")
        assert target.read_bytes() != first
        assert [p.name for p in target.parent.iterdir()] == ["depth.png"]
    finally:
        storage.reset_store(token)


def test_a_large_raster_is_downsampled_for_its_image(tmp_path, backends):
    _raster(tmp_path / "runs" / "RUN" / "big.tif", side=3000)
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        uri = display.show({"layer_type": "raster", "uri": "s3://runs/RUN/big.tif", "layer_id": "big"},
                           root=tmp_path, run_id="RUN")
        assert uri == []
        assert _png_size((tmp_path / "runs" / "RUN" / "views" / "big.png").read_bytes()) == (800, 600)
    finally:
        storage.reset_store(token)


def test_a_chart_display_is_drawn_into_the_run(tmp_path, backends):
    payload = {"vega_lite_spec": {"mark": "line", "encoding": {"x": {"field": "t"}, "y": {"field": "v"}},
                                  "data": {"values": [{"t": 0, "v": 1}, {"t": 1, "v": 2}]}},
               "title": "Series"}
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        display.chart(payload, run_id="RUN", name="series")
        assert (tmp_path / "runs" / "RUN" / "views" / "series.png").is_file()
    finally:
        storage.reset_store(token)


def test_a_display_with_no_run_writes_no_image_and_a_bad_one_never_raises(tmp_path, backends):
    _raster(tmp_path / "a.tif")
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        display.show({"layer_type": "raster", "uri": "a.tif"}, root=tmp_path)
        assert not (tmp_path / "runs").exists()
        assert display.write_view("RUN", {"layer_type": "point-cloud"}) is None
    finally:
        storage.reset_store(token)


def _depth_row(tmp_path):
    _raster(tmp_path / "data" / "depth.tif")
    return {"layer_type": "raster", "uri": "s3://data/depth.tif", "layer_id": "depth", "name": "Depth"}


def test_a_fetched_input_writes_its_png_into_the_bound_case_and_replaces_it(tmp_path, backends):
    row = _depth_row(tmp_path)
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        display.fetched("spec", {}, row, visualize=None, purpose="bed")
        target = tmp_path / "data" / "views" / "depth.png"
        first = target.read_bytes()
        assert _png_size(first)[0] <= 800 and _png_size(first)[1] <= 600
        target.write_bytes(b"old")
        display.fetched("spec", {}, row, visualize=None, purpose="bed")
        assert target.read_bytes() == first
    finally:
        storage.reset_store(token)


def test_a_fetched_input_with_no_case_bound_or_the_setting_off_writes_no_image(tmp_path, backends, user_settings):
    row = _depth_row(tmp_path)
    display.fetched("spec", {}, row, visualize=None, purpose="bed")
    assert not (tmp_path / "data" / "views").exists()
    user_settings(DISPLAY_FETCHED=False)
    token = storage.bind_store(storage.FileStore(tmp_path))
    try:
        display.fetched("spec", {}, row, visualize=None, purpose="bed")
    finally:
        storage.reset_store(token)
    assert not (tmp_path / "data" / "views").exists()


def test_a_show_inside_a_case_writes_its_png_to_the_cases_views(tmp_path, backends):
    row = _depth_row(tmp_path)
    display.show(row, root=tmp_path)
    assert _png_size((tmp_path / "data" / "views" / "depth.png").read_bytes())[0] <= 800


def test_a_fetched_input_with_no_store_bound_writes_into_the_case_its_host_bound(tmp_path, backends):
    row = _depth_row(tmp_path)
    token = display.bind_views(tmp_path)
    try:
        display.fetched("spec", {}, row, visualize=None, purpose="bed")
    finally:
        display.reset_views(token)
    assert _png_size((tmp_path / "data" / "views" / "depth.png").read_bytes())[0] <= 800
