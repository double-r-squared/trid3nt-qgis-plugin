"""A survey on a project datum reaches the run's frame through its own published shift, down the declared chain.

A recorded Willamette River package (CENWP, every point on CRD in survey feet; its metadata states CRD 5.28 feet above NAVD88)
is fetched through the router's route with the executor stood in, then gridded, turned to elevation and moved to NAVD88: the
shift is read off the sidecar the fetch recorded, and the final layer states NAVD88 and the shift as provenance."""

from __future__ import annotations

import asyncio
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from shapely.geometry import box

from trid3nt import case, find
from trid3nt.routines.grid_soundings import grid_soundings
from trid3nt.routines.to_datum import to_datum
from trid3nt.routines.to_elevation import to_elevation

_PACKAGES = Path(__file__).resolve().parents[1] / "fixtures" / "ehydro"
_SURVEY = "WR_03_WR3_20260218_CS"
_SHIFT_M = round(5.28 * 1200.0 / 3937.0, 4)


@pytest.fixture
def fetched(tmp_path, monkeypatch):
    """The survey as the router returns it: points on CRD, the sidecar holding the item and its package text."""
    from trid3nt.sources import cache
    from trid3nt.sources._router import registration, router
    from trid3nt.sources._router.executors import features
    from trid3nt.sources._router.executors.vector_fgb import features_to_fgb_bytes

    spec = registration.get_spec("usace.ehydro.survey_data")
    points = gpd.read_file(_PACKAGES / f"{_SURVEY}_SurveyPoint_head60.fgb").to_crs(4326)
    data = features_to_fgb_bytes(
        [{"type": "Feature", "geometry": g.__geo_interface__, "properties": p}
         for g, p in zip(points.geometry, points.drop(columns="geometry").to_dict("records"))], spec, {})
    xml = (_PACKAGES / f"{_SURVEY}.XML").read_text()

    def execute(_spec, _params):
        cache.record_item_metadata([{"properties": {"surveyjobidpk": _SURVEY}, "package": {f"{_SURVEY}.XML": xml}}],
                                   [box(*points.total_bounds)])
        return data

    monkeypatch.setattr(features, "execute", execute)
    west, south, east, north = points.total_bounds
    return lambda: router.route(spec, {"bbox": (west - 0.01, south - 0.01, east + 0.01, north + 0.01)}), points


def _read(c, layer):
    with rasterio.open(c.path(layer.uri) if str(layer.uri).startswith("s3://") else layer.uri) as src:
        return src.read(1)


def test_the_published_shift_reaches_to_datum_through_every_operation_that_derives_from_the_fetch(tmp_path, fetched):
    fetch, points = fetched
    c = case(tmp_path / "case")
    with c.bound():
        layer = fetch()
        gridded = grid_soundings(layer)
        elevation = to_elevation(gridded)
        assert gridded.metadata_uri == elevation.metadata_uri == layer.metadata_uri
        moved = to_datum(elevation, "NAVD88")
        values = _read(c, moved)
    assert moved.vertical_datum == "NAVD88" and moved.quantity == "bed_elevation_m"
    assert any(f"{_SHIFT_M:+.3f} m between CRD and NAVD88" in note and "own package metadata" in note for note in moved.notes)
    depth_m = points["Z_depth"].to_numpy() * 1200.0 / 3937.0
    held = values[np.isfinite(values)]
    assert held.min() == pytest.approx(_SHIFT_M - depth_m.max(), abs=0.05) and held.max() == pytest.approx(_SHIFT_M - depth_m.min(), abs=0.05)


def test_a_layer_already_moved_onto_the_shifts_frame_is_shifted_by_nothing_when_asked_for_another(tmp_path, fetched):
    from trid3nt.inputs.vertical_datum import published_offset

    fetch, _points = fetched
    c = case(tmp_path / "case")
    with c.bound():
        layer = fetch()
        assert published_offset({"vertical_datum": "CRD", "metadata_uri": layer.metadata_uri}).metres == _SHIFT_M
        moved = to_datum(to_elevation(grid_soundings(layer)), "NAVD88")
        assert published_offset({"vertical_datum": moved.vertical_datum, "metadata_uri": moved.metadata_uri}) is None


def test_the_declarative_chain_states_the_run_frame_and_the_published_shift_as_provenance(tmp_path, fetched, monkeypatch):
    from trid3nt.inputs.input import Input
    from trid3nt.inputs.slots import BED
    from trid3nt.runtime import fill
    from trid3nt.runtime.chains import Chains

    fetch, _points = fetched
    c = case(tmp_path / "case")
    with c.bound():
        layer = fetch()
        root = (find("terrain").fetch("usace.ehydro.survey_data").pipe(grid_soundings).pipe(to_elevation)
                .pipe(to_datum, "NAVD88", at=[-122.67, 45.52]))
        row = Input(BED, name="bed").find("terrain")
        env = fill._Env(run={"vertical_frame": "NAVD88"}, data={})

        async def context(*args):
            return {}

        async def request(env, head, pinned, options, old, **kwargs):
            return {"source": pinned, "request": {}, "source_version": "test", "rank": 1, "count": 1}

        async def fetching(*args):
            return layer

        for name, fn in (("_chain_context", context), ("_chain_request", request), ("_chain_fetch", fetching)):
            monkeypatch.setattr(fill, name, fn)
        monkeypatch.setattr(fill, "_chain_feedback", lambda *args: None)
        scratch = c.root / "cache" / "chain"
        scratch.mkdir(parents=True)
        final = asyncio.run(Chains(c.lock, "model", {"bed": root}, {}, scratch).resolve(env, row, root))
    assert final.vertical_datum == "NAVD88"
    assert any("own package metadata" in note and "CRD" in note for note in final.notes)


def test_an_interpolated_surface_points_back_at_the_same_sidecar(tmp_path, fetched):
    from shapely.geometry import mapping

    from trid3nt.routines.interpolate_surface import interpolate_surface

    fetch, points = fetched
    c = case(tmp_path / "case")
    with c.bound():
        layer = fetch()
        gridded = grid_soundings(layer)
        filled = interpolate_surface(gridded, region=mapping(box(*points.total_bounds)), algorithm="inverse_distance", max_distance=500)
    assert filled.metadata_uri == layer.metadata_uri
