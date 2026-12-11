"""``usgs.nhdplus_hr.<layer>.hu4_gdb``: the NHDPlus HR layers read from USGS's own per-hydrologic-unit file geodatabases.

Offline over a recorded excerpt of the 0104 package (the three layers inside the bbox below, 4269 as the package stores
them) and its published metadata: which packages a box meets are the stated extents' answer, the read is windowed to the
box in the layer's CRS and keeps every column the publisher states, and the sidecar holds each package's own metadata."""

from __future__ import annotations

import io
from pathlib import Path

import pyogrio
import pytest

from trid3nt.sources._router.errors import RouterInputError
from trid3nt.sources._router.executors import features
from trid3nt.sources._router.spec import compose_specs_from_tree

_FIX = Path(__file__).resolve().parents[1] / "fixtures" / "nhd_hu4"
_BOX = (-70.5, 44.0, -70.3, 44.2)
_LAYERS = {"nhdflowline": "NHDFlowline", "nhdwaterbody": "NHDWaterbody", "nhdarea": "NHDArea"}
_NAMES = [f"usgs.nhdplus_hr.{key}.hu4_gdb" for key in _LAYERS]
_BUCKET = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Hydrography/NHDPlusHR/Beta/GDB/"


@pytest.fixture(scope="module")
def specs():
    return compose_specs_from_tree()


@pytest.mark.parametrize("name", _NAMES)
def test_the_row_is_named_for_the_publishers_id_and_is_its_own_source(specs, name):
    spec = specs[name]
    assert spec.stac_id == "usgs/nhdplus-hr/" + name.split(".")[2] + "/hu4-gdb"
    assert (spec.ingest or {})["access"] == "features" and spec.hooks is None
    assert not any("MapServer" in str(endpoint.url) for endpoint in spec.endpoints.values())
    read = spec.ingest["features"]["read"]
    assert (read["container"], read["layer"], read["window"]) == (".gdb", _LAYERS[name.split(".")[2]], True)


def test_every_listed_package_states_its_own_extent_and_the_interior_repeats_are_not_listed(specs):
    files = specs[_NAMES[0]].ingest["features"]["files"]
    assert len(files) == 254
    assert all(f["url"].startswith(_BUCKET) and f["url"].endswith("_GDB.zip") and len(f["footprint"]) == 1 for f in files)
    assert not [f for f in files if "i_HU4" in f["url"]]
    assert {tuple(f["url"] for f in specs[n].ingest["features"]["files"]) for n in _NAMES} == {tuple(f["url"] for f in files)}


def test_a_box_meets_the_packages_whose_stated_extent_it_meets_and_four_is_the_most(specs):
    spec = specs[_NAMES[0]]
    names = [u["url"].rsplit("/", 1)[1] for u in features.locate(spec, {"bbox": (-70.45, 44.05, -70.44, 44.06)})]
    assert "NHDPLUS_H_0104_HU4_GDB.zip" in names and len(names) <= 4
    with pytest.raises(RouterInputError) as wide:
        features.locate(spec, {"bbox": (-80.0, 35.0, -70.0, 45.0)})
    assert "Narrow the bbox" in str(wide.value)


@pytest.mark.parametrize("name", _NAMES)
def test_a_layer_is_windowed_to_the_box_and_keeps_every_column_the_publisher_states(specs, monkeypatch, name):
    layer = _LAYERS[name.split(".")[2]]
    excerpt = _FIX / f"{layer}_0104_head20.fgb"
    monkeypatch.setattr(features, "locate", lambda _s, _p: [{"url": _BUCKET + "NHDPLUS_H_0104_HU4_GDB.zip"}])
    monkeypatch.setattr(features, "_path", lambda _s, _r, _u: str(excerpt))
    monkeypatch.setattr(features, "_layer", lambda _r, _p: None)
    monkeypatch.setattr(features, "_members", lambda *_a: {})
    held = pyogrio.read_dataframe(excerpt)
    frame = pyogrio.read_dataframe(io.BytesIO(features.execute(specs[name], {"bbox": _BOX})))
    assert len(frame) == len(held) and frame.crs.to_epsg() == 4326
    assert set(held.columns) <= set(frame.columns) and {"Permanent_Identifier", "FType", "FCode", "NHDPlusID"} <= set(frame.columns)


def test_a_box_beside_the_features_reads_none_of_them(specs, monkeypatch):
    from trid3nt.sources._router.errors import RouterEmptyError

    monkeypatch.setattr(features, "locate", lambda _s, _p: [{"url": _BUCKET + "NHDPLUS_H_0104_HU4_GDB.zip"}])
    monkeypatch.setattr(features, "_path", lambda _s, _r, _u: str(_FIX / "NHDFlowline_0104_head20.fgb"))
    monkeypatch.setattr(features, "_layer", lambda _r, _p: None)
    monkeypatch.setattr(features, "_members", lambda *_a: {})
    with pytest.raises(RouterEmptyError):
        features.execute(specs[_NAMES[0]], {"bbox": (-71.2, 43.95, -71.19, 43.96)})


def test_the_window_is_the_box_moved_to_the_layers_own_crs():
    west, south, east, north = features._layer_bbox(str(_FIX / "NHDFlowline_0104_head20.fgb"), None, _BOX)
    assert (west, south, east, north) == pytest.approx(_BOX, abs=1e-4)


def test_the_package_text_the_publisher_ships_is_recorded_beside_the_read(specs, monkeypatch):
    from trid3nt.sources import cache

    xml = (_FIX / "NHDPLUS_H_0104_HU4_GDB.xml").read_text(errors="replace")
    url = _BUCKET + "NHDPLUS_H_0104_HU4_GDB.zip"
    spec = specs[_NAMES[0]]
    monkeypatch.setattr(features, "locate", lambda _s, _p: [{"url": url}])
    monkeypatch.setattr(features, "_path", lambda _s, _r, _u: str(_FIX / "NHDFlowline_0104_head20.fgb"))
    monkeypatch.setattr(features, "_layer", lambda _r, _p: None)
    monkeypatch.setattr(features, "_members", lambda _s, _u, suffixes: {"NHDPLUS_H_0104_HU4_GDB.xml": xml})
    recorded = {}
    monkeypatch.setattr(cache, "record_provenance", lambda data: recorded.update(data))
    features.execute(spec, {"bbox": _BOX})
    assert recorded["files"] == [{"url": url, "package": {"NHDPLUS_H_0104_HU4_GDB.xml": xml}}]
    assert "North American Datum of 1983" in xml


@pytest.mark.parametrize("name", _NAMES)
def test_the_source_is_found_through_its_class(class_routes_to_the_match, name):
    class_routes_to_the_match("hydrography", name)


def test_the_mapserver_rows_rank_before_these_and_these_stay_on_the_list():
    from trid3nt.runtime.match import Need, ranked_choice

    _, order = ranked_choice(Need(slot="streams", data_class="hydrography", aoi=_BOX))
    staged = [n for n in order if n.endswith(".hu4_gdb")]
    served = [n for n in order if n.startswith("usgs.nhdplus_hr.") and n.endswith(".features")]
    assert sorted(staged) == sorted(_NAMES)
    assert max(order.index(n) for n in served) < min(order.index(n) for n in staged)


def _served_zip(tmp_path, monkeypatch):
    """A package as the bucket serves one: a ``.gdb`` folder and the publisher's text beside it, behind a stubbed GET."""
    import zipfile

    from trid3nt.sources._router.executors import release

    name = "NHDPLUS_H_2008_HU4_GDB"
    packed = tmp_path / "served.zip"
    with zipfile.ZipFile(packed, "w") as zf:
        zf.writestr(f"{name}.gdb/a00000001.gdbtable", b"table")
        zf.writestr(f"{name}.xml", "<metadata/>")
    body = packed.read_bytes()
    calls = []

    class _Response:
        def __enter__(self): return self
        def __exit__(self, *_a): return False
        def raise_for_status(self): pass
        def iter_content(self, _n): yield body

    import requests
    monkeypatch.setattr(requests, "get", lambda url, **_k: calls.append(url) or _Response())
    monkeypatch.setattr(release, "releases_root", lambda: tmp_path / "releases")
    return name, body, calls


def test_a_stored_package_is_downloaded_once_and_read_from_the_store(specs, tmp_path, monkeypatch):
    name, body, calls = _served_zip(tmp_path, monkeypatch)
    spec = specs[_NAMES[0]]
    url = _BUCKET + f"{name}.zip"
    entry = next(f for f in spec.ingest["features"]["files"] if f["url"] == url)
    monkeypatch.setitem(entry, "bytes", len(body))
    first = features._stored(spec, url, ".gdb")
    again = features._stored(spec, url, ".gdb")
    assert first == again and (first / "a00000001.gdbtable").read_bytes() == b"table" and calls == [url]
    assert features._members(spec, features._package_url(spec, {"stored": True}, url), [".xml"]) == {f"{name}.xml": "<metadata/>"}


def test_a_package_whose_size_is_not_the_listed_one_is_deleted_and_refused(specs, tmp_path, monkeypatch):
    from trid3nt.sources._router.errors import RouterUpstreamError

    name, body, _calls = _served_zip(tmp_path, monkeypatch)
    spec = specs[_NAMES[0]]
    url = _BUCKET + f"{name}.zip"
    entry = next(f for f in spec.ingest["features"]["files"] if f["url"] == url)
    monkeypatch.setitem(entry, "bytes", len(body) + 1)
    with pytest.raises(RouterUpstreamError) as short:
        features._stored(spec, url, ".gdb")
    assert "the publisher lists" in str(short.value)
    assert not list((tmp_path / "releases").rglob("*.zip*"))
