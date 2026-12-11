"""The release executor: a published archive downloaded once, verified, and read as published.

Offline. The network edge is ``requests.get``; the archive is a small zip built here holding one Albers raster
and a metadata file, served from memory. What is exercised is the decisions - what a second read touches, what a
wrong checksum or a missing member does, which cells a window reads in the member's own grid, and what the
sidecar says."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from trid3nt.sources import cache
from trid3nt.sources._router.errors import RouterEmptyError, RouterInputError, RouterUpstreamError
from trid3nt.sources._router.executors import release
from trid3nt.sources._router.registration import get_spec
from trid3nt.sources._router.router import validate_params

_ALBERS = ("+proj=aea +lat_0=23 +lat_1=29.5 +lat_2=45.5 +lon_0=-96 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs")
_DOI = "10.5066/TEST0001"
_MEMBER = "Output/grid_250.tif"
_XML = "Output/grid_250.tif.aux.xml"


def _published_raster(path: Path) -> np.ndarray:
    """A 250 m Albers grid over central Iowa: value = row * 1000 + column, nodata -32768 along column 0."""
    rows, cols = 400, 400
    values = (np.arange(rows)[:, None] * 1000 + np.arange(cols)[None, :]).astype("float32")
    values[:, 0] = -32768.0
    with rasterio.open(path, "w", driver="GTiff", width=cols, height=rows, count=1, dtype="float32", crs=_ALBERS,
                       transform=from_origin(150000.0, 2125000.0, 250.0, 250.0),
                       nodata=-32768.0, tiled=True, blockxsize=256, blockysize=256) as dst:
        dst.write(values, 1)
        dst.update_tags(units="m", quantity="depth")
    return values


@pytest.fixture
def served(tmp_path, monkeypatch):
    """An archive served in memory; the store is a folder of the test. Returns the archive row, the raster as published and the call log."""
    import requests

    monkeypatch.setenv("TRID3NT_HOME", str(tmp_path / "home"))
    raster = tmp_path / "grid.tif"
    values = _published_raster(raster)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(raster, _MEMBER)
        zf.writestr(_XML, "<PAMDataset><Metadata>verbatim</Metadata></PAMDataset>")
        zf.writestr("Output/other.txt", "not read")
    body = buffer.getvalue()
    calls = []

    class Response:
        def __init__(self, data):
            self._data = data

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, size):
            for start in range(0, len(self._data), size):
                yield self._data[start:start + size]

    def get(url, **kwargs):
        calls.append(url)
        return Response(served.body)

    served.body = body
    monkeypatch.setattr(requests, "get", get)
    archive = {"name": "Output.zip", "url": "https://sb.example/Output.zip", "sha256": hashlib.sha256(body).hexdigest()}
    return archive, values, calls


def _spec(archive, **release_keys):
    base = get_spec("usgs.conus_surficial_groundwater.water_table_depth")
    release_row = {"doi": _DOI, "citation": "Test, 2020", "archive": archive, "member": _MEMBER, **release_keys}
    return base.model_copy(update={"ingest": {"access": "release", "release": release_row}})


def _iowa(spec, bbox=(-93.68, 41.66, -93.63, 41.69)):
    return validate_params(spec, {"bbox": bbox})


def _cells_at(path: Path, bbox):
    """The published cells the AOI covers, read straight from the raster the test wrote: ((row0, row1), (col0, col1))."""
    import math

    from rasterio.warp import transform_bounds

    with rasterio.open(path) as src:
        west, south, east, north = transform_bounds("EPSG:4326", src.crs, *bbox, densify_pts=21)
        left, top = ~src.transform * (west, north)
        right, bottom = ~src.transform * (east, south)
    return (math.floor(top), math.ceil(bottom)), (math.floor(left), math.ceil(right))


def test_the_window_is_the_published_cells_in_the_published_grid(served, tmp_path):
    archive, values, _ = served
    spec = _spec(archive)
    grid, transform, crs = release.read(spec, _iowa(spec))
    (r0, r1), (c0, c1) = _cells_at(tmp_path / "grid.tif", (-93.68, 41.66, -93.63, 41.69))
    assert crs.to_proj4() == rasterio.crs.CRS.from_string(_ALBERS).to_proj4()
    assert (transform.a, transform.e) == (250.0, -250.0)
    assert grid.shape == (r1 - r0, c1 - c0)
    assert np.array_equal(grid, values[r0:r1, c0:c1], equal_nan=True)


def test_published_nodata_reads_as_nan_never_as_a_value(served):
    archive, _, _ = served
    spec = _spec(archive)
    grid, _, _ = release.read(spec, validate_params(spec, {"bbox": (-94.3, 41.6, -94.1, 41.7)}))
    assert np.isnan(grid[:, 0]).all() and np.isfinite(grid[:, 1:]).all()
    assert not (grid == -32768.0).any()


def test_the_first_read_downloads_and_a_second_touches_no_network(served, monkeypatch):
    import requests

    archive, _, calls = served
    spec = _spec(archive)
    first, _, _ = release.read(spec, _iowa(spec))
    assert calls == [archive["url"]]
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("the second read must not use the network"))
    again, _, _ = release.read(spec, _iowa(spec, (-93.67, 41.665, -93.64, 41.685)))
    assert again.size
    other = _spec(archive, member="Output/grid_250.tif")
    release.read(other, _iowa(other))
    assert first.size and len(calls) == 1


def test_a_second_member_of_the_same_archive_is_cut_from_the_stored_archive(served, monkeypatch):
    import requests

    archive, _, calls = served
    release.read(_spec(archive), _iowa(_spec(archive)))
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("the archive is already stored"))
    path = release.member_path(_spec(archive), _spec(archive).ingest["release"], "Output/other.txt")
    assert path.read_text() == "not read" and len(calls) == 1


def test_a_wrong_sha256_refuses_naming_the_archive_and_deletes_the_download(served):
    archive, _, _ = served
    spec = _spec({**archive, "sha256": "0" * 64})
    with pytest.raises(RouterUpstreamError) as raised:
        release.read(spec, _iowa(spec))
    assert raised.value.error_code == "WATER_TABLE_RELEASE_CHECKSUM" and raised.value.retryable is False
    assert "Output.zip" in str(raised.value) and "0" * 64 in str(raised.value)
    assert not [p for p in release.releases_root().rglob("*") if p.is_file() and p.name != ".lock"]


def test_a_member_the_archive_does_not_hold_refuses_by_name(served):
    archive, _, _ = served
    spec = _spec(archive, member="Output/absent.tif")
    with pytest.raises(RouterUpstreamError) as raised:
        release.read(spec, _iowa(spec))
    assert raised.value.error_code == "WATER_TABLE_RELEASE_MEMBER"
    assert "Output/absent.tif" in str(raised.value) and "Output.zip" in str(raised.value)


def test_the_sidecar_carries_the_doi_archive_member_tags_and_the_shipped_metadata_verbatim(served):
    archive, _, _ = served
    spec = _spec(archive, metadata=[_XML])
    recorder = cache.ProvenanceRecorder()
    with cache._bind_recorder(recorder):
        release.read(spec, _iowa(spec))
    held = recorder.data["release"]
    assert held["doi"] == _DOI and held["citation"] == "Test, 2020"
    assert held["archive"] == archive and held["member"] == _MEMBER
    assert held["tags"]["dataset"] == {"quantity": "depth", "units": "m", "AREA_OR_POINT": "Area"}
    assert held["metadata"] == {_XML: "<PAMDataset><Metadata>verbatim</Metadata></PAMDataset>"}


def test_a_bbox_off_the_published_grid_is_an_empty_answer(served):
    archive, _, _ = served
    spec = _spec(archive)
    with pytest.raises(RouterEmptyError) as raised:
        release.read(spec, _iowa(spec, (-80.0, 30.0, -79.9, 30.1)))
    assert raised.value.error_code == "WATER_TABLE_EMPTY"


def test_a_window_past_the_cell_ceiling_refuses_naming_the_ceiling(served, monkeypatch):
    archive, _, _ = served
    monkeypatch.setattr(release, "MAX_GRID_PX", 10)
    spec = _spec(archive)
    with pytest.raises(RouterInputError) as raised:
        release.read(spec, _iowa(spec))
    assert raised.value.error_code == "WATER_TABLE_INPUT_INVALID" and "10 cells per axis" in str(raised.value)


def test_a_release_keyed_by_a_param_reads_the_release_that_param_names(served):
    archive, _, calls = served
    spec = get_spec("usgs.conus_groundwater_recharge")
    spec = spec.model_copy(update={"ingest": {"access": "release", "release": {"by_param": {
        "param": "source", "map": {"reitz_2017": {"doi": _DOI, "archive": archive, "member": _MEMBER},
                                   "wolock_2003": {"doi": _DOI, "archive": archive, "member": "Output/absent.tif"}}}}}})
    grid, _, _ = release.read(spec, validate_params(spec, {"bbox": (-93.68, 41.66, -93.63, 41.69), "source": "reitz_2017"}))
    assert grid.size
    with pytest.raises(RouterUpstreamError):
        release.read(spec, validate_params(spec, {"bbox": (-93.68, 41.66, -93.63, 41.69), "source": "wolock_2003"}))


def test_the_store_is_the_releases_root_setting_else_the_config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TRID3NT_HOME", str(tmp_path / "home"))
    assert release.releases_root() == tmp_path / "home" / "releases"
    monkeypatch.setattr("trid3nt.settings.startup", lambda name: str(tmp_path / "elsewhere"))
    assert release.releases_root() == tmp_path / "elsewhere"


@pytest.mark.parametrize("name", ["usgs.conus_surficial_groundwater.water_table_depth", "usgs.conus_surficial_groundwater.transmissivity", "usgs.conus_groundwater_recharge"])
def test_the_groundwater_records_read_a_published_release_and_name_no_object_store(name):
    spec = get_spec(name)
    assert spec.ingest["access"] == "release"
    text = spec.model_dump_json()
    assert "s3://" not in text and "staged" not in text
    releases = spec.ingest["release"]["by_param"]["map"].values() if "by_param" in spec.ingest["release"] \
        else [spec.ingest["release"]]
    for row in releases:
        assert row["doi"].startswith("10.5066/") and len(row["archive"]["sha256"]) == 64
        assert row["archive"]["url"].startswith("https://") and row["member"]
