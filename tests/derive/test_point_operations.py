"""``grid_points`` and ``join_by_key``: operations over layers of points and features, offline.

Each declares the kinds it reads and gives, is excluded for a kind it cannot read, refuses by name, and runs as a link of a
chain that expands into case.py and replays from the lock with its fetch pinned."""

from __future__ import annotations

import asyncio
import json

import numpy as np
import pytest
import rasterio

from trid3nt import case, find
from trid3nt.assist.connections import Need, candidates, link_port
from trid3nt.assist.ports import Port
from trid3nt.routines import OpsError
from trid3nt.routines.grid_points import grid_points
from trid3nt.routines.join_by_key import join_by_key

_BOUNDS = (-82.5, 27.0, -80.5, 29.0)


def _points(tmp_path, rows, name="points.geojson"):
    features = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": {"group_energy": e}}
                for lon, lat, e in rows]
    path = tmp_path / name
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return {"uri": str(path), "name": "lightning", "layer_type": "vector"}


def _grid(c, layer, **kw):
    with c.bound():
        result = grid_points(layer, **kw)
        with rasterio.open(c.path(result.uri)) as src:
            return result, src.read(1), src.transform, src.crs


def test_each_point_adds_its_value_to_the_cell_holding_it_and_an_empty_cell_is_nodata(tmp_path):
    layer = _points(tmp_path, [(-81.51, 27.99, 2.0), (-81.52, 27.98, 3.0), (-80.51, 28.99, 7.0), (-70.0, 28.0, 99.0)])
    result, grid, transform, crs = _grid(case(tmp_path / "case"), layer, field="group_energy", cell=0.5, bounds=_BOUNDS)
    assert grid.shape == (4, 4) and str(crs) == "EPSG:4326"
    assert np.nansum(grid) == pytest.approx(12.0) and np.isfinite(grid).sum() == 2
    row, col = rasterio.transform.rowcol(transform, -81.51, 27.99)
    assert grid[row, col] == pytest.approx(5.0)
    assert result.style["ramp"] == "purples" and result.style["scale"]["transform"] == "log"


def test_the_layer_it_came_from_is_pointed_back_at(tmp_path):
    layer = {**_points(tmp_path, [(-81.5, 28.0, 1.0)]), "metadata_uri": "s3://b/k.json"}
    result, *_ = _grid(case(tmp_path / "case"), layer, field="group_energy", cell=0.5, bounds=_BOUNDS)
    assert result.metadata_uri == "s3://b/k.json"


@pytest.mark.parametrize("kwargs, code", [
    ({"field": "nothing", "cell": 0.5, "bounds": _BOUNDS}, "GRID_POINTS_FIELD"),
    ({"field": "group_energy", "cell": 0.0, "bounds": _BOUNDS}, "GRID_POINTS_ARGUMENT"),
    ({"field": "group_energy", "cell": 0.5, "bounds": (-80.5, 27.0, -82.5, 29.0)}, "GRID_POINTS_ARGUMENT"),
    ({"field": "group_energy", "cell": 0.5, "bounds": (10.0, 10.0, 11.0, 11.0)}, "GRID_POINTS_EMPTY"),
])
def test_a_grid_nothing_can_lay_refuses_by_name(tmp_path, kwargs, code):
    with case(tmp_path / "case").bound(), pytest.raises(OpsError) as refused:
        grid_points(_points(tmp_path, [(-81.5, 28.0, 1.0)]), **kwargs)
    assert refused.value.error_code == code


def _reaches_and_table(tmp_path, *, table=None):
    reaches = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[-84.9, 34.2], [-84.8, 34.3]]},
         "properties": {"nhdplus_comid": 101, "name": "a"}},
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[-84.8, 34.3], [-84.7, 34.4]]},
         "properties": {"nhdplus_comid": "102", "name": "b"}},
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[-84.7, 34.4], [-84.6, 34.5]]},
         "properties": {"nhdplus_comid": 999, "name": "c"}}]}
    rows = table if table is not None else [{"feature_id": 101.0, "streamflow": 1.5}, {"feature_id": 102, "streamflow": 2.5}]
    values = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None, "properties": r} for r in rows]}
    a, b = tmp_path / "reaches.geojson", tmp_path / "table.geojson"
    a.write_text(json.dumps(reaches))
    b.write_text(json.dumps(values))
    return {"uri": str(a), "name": "reaches", "metadata_uri": "s3://b/r.json"}, {"uri": str(b), "name": "flow"}


def _joined(c, result):
    with open(c.path(result.uri), encoding="utf-8") as handle:
        return json.load(handle)["features"]


def test_the_fields_of_the_other_layer_join_the_features_that_share_the_key_and_keep_their_geometry(tmp_path):
    reaches, table = _reaches_and_table(tmp_path)
    c = case(tmp_path / "case")
    with c.bound():
        result = join_by_key(reaches, table, on="nhdplus_comid", other_on="feature_id")
        features = _joined(c, result)
    assert [(f["properties"]["nhdplus_comid"], f["properties"]["streamflow"]) for f in features] == [(101, 1.5), ("102", 2.5)]
    assert all(f["geometry"]["type"] == "LineString" for f in features) and result.metadata_uri == "s3://b/r.json"


@pytest.mark.parametrize("table, code", [
    ([{"feature_id": 101, "streamflow": 1.0}, {"feature_id": 101, "streamflow": 2.0}], "JOIN_BY_KEY_DUPLICATE"),
    ([{"feature_id": 7, "streamflow": 1.0}], "JOIN_BY_KEY_EMPTY"),
    ([{"feature_id": 101, "name": "x"}], "JOIN_BY_KEY_FIELD_CLASH"),
])
def test_a_join_the_keys_cannot_support_refuses_by_name(tmp_path, table, code):
    reaches, other = _reaches_and_table(tmp_path, table=table)
    with case(tmp_path / "case").bound(), pytest.raises(OpsError) as refused:
        join_by_key(reaches, other, on="nhdplus_comid", other_on="feature_id")
    assert refused.value.error_code == code


def _after(have, want=None):
    return {chain[0].id for chain in candidates(Need(want, have)) if len(chain) == 1}


def test_the_kinds_each_declares_admit_what_it_reads_and_exclude_what_it_cannot():
    point, line, raster = Port("vector", "point"), Port("vector", "polyline"), Port("raster")
    assert "grid_points" in _after(point) and "grid_points" not in _after(line)
    assert "grid_points" not in _after(raster) and "join_by_key" not in _after(raster)
    assert "join_by_key" in _after(line) and "join_by_key" in _after(point)
    assert "grid_points" in _after(point, Port("raster")) and "join_by_key" not in _after(point, Port("raster"))


def test_a_source_of_points_is_found_compatible_with_the_gridding_through_its_declared_output():
    from trid3nt.sources._router.registration import get_spec

    spec = get_spec("noaa.goes.glm")
    assert (spec.output.layer_type, spec.output.style["geometry"]) == ("vector", "point")
    link = find("terrain").fetch("noaa.goes.glm").pipe(grid_points, field="group_energy", cell=0.02, bounds=_BOUNDS)
    assert link_port(link) == Port("raster")


def test_the_gridding_runs_as_a_link_that_replays_from_the_pinned_fetch(monkeypatch, tmp_path):
    from trid3nt.inputs.input import Input
    from trid3nt.inputs.slots import BED
    from trid3nt.runtime import fill
    from trid3nt.runtime.chains import Chains

    source = _points(tmp_path, [(-81.51, 27.99, 2.0), (-80.51, 28.99, 7.0)])
    c = case(tmp_path / "case")
    root = find("terrain").fetch("usgs.three_dep.one_3_arcsec").pipe(grid_points, field="group_energy", cell=0.5, bounds=_BOUNDS)
    row = Input(BED, name="bed").find("terrain")
    env = fill._Env(run={"vertical_frame": "NAVD88"}, data={})

    async def context(*args):
        return {}

    async def request(env, head, pinned, options, old, **kwargs):
        return {"source": pinned, "request": {}, "source_version": "test", "rank": 1, "count": 1}

    async def fetched(*args):
        return source

    for name, fn in (("_chain_context", context), ("_chain_request", request), ("_chain_fetch", fetched)):
        monkeypatch.setattr(fill, name, fn)
    monkeypatch.setattr(fill, "_chain_feedback", lambda *args: None)
    first_scratch = c.root / "cache" / "first"
    first_scratch.mkdir(parents=True)
    with c.bound():
        graph = Chains(c.lock, "model", {"bed": root}, {}, first_scratch)
        first = asyncio.run(graph.resolve(env, row, root))
        record = graph.record()
        with graph.values.publish(graph.rows, {}):
            c.lock.data["chains"] = {"version": 1, "models": {"model": record}}
            c.lock.save()
    assert next(iter(record["links"].values()))["kind"] == "fetch"
    pipe = [r for r in record["links"].values() if r["kind"] == "pipe"][0]
    assert pipe["args"] == {"field": "group_energy", "cell": 0.5, "bounds": {"$tuple": list(_BOUNDS)}}

    async def never(*args):
        raise AssertionError("a pinned source was fetched again")

    monkeypatch.setattr(fill, "_chain_fetch", never)
    second_scratch = c.root / "cache" / "second"
    second_scratch.mkdir()
    with c.bound():
        second = asyncio.run(Chains(c.lock, "model", {"bed": root}, {}, second_scratch).resolve(env, row, root))
    assert first.name == second.name and first.bbox == second.bbox


def test_large_grid_reaches_rasterization_without_allocating_it(tmp_path, monkeypatch):
    def capture(*args, **kwargs):
        assert kwargs["out_shape"] == (2_000_000, 2_000_000)
        raise StopIteration

    monkeypatch.setattr("rasterio.features.rasterize", capture)
    with case(tmp_path / "case").bound(), pytest.raises(StopIteration):
        grid_points(_points(tmp_path, [(-81.5, 28.0, 1.0)]), field="group_energy", cell=1e-6, bounds=_BOUNDS)
