"""Offline survey gridding, interpolation, and ordered merge checks."""

from __future__ import annotations

import json
import os
import tempfile

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from trid3nt import case
from trid3nt_contracts.execution import LayerURI
from trid3nt.inputs.bed import RASTER, bed
from trid3nt.inputs.run_notes import bind_notes, drain_notes
from trid3nt.inputs.user_input import UserInputError
from trid3nt.routines.grid_soundings import grid_soundings
from trid3nt.routines.interpolate_surface import interpolate_surface
from trid3nt.routines.merge_surfaces import merge_surfaces
from trid3nt.routines._raster_layers import FILLED

_LON, _LAT, _STEP = -122.67, 45.52, 0.0001


@pytest.fixture(autouse=True)
def _written_locally(monkeypatch, tmp_path):
    from trid3nt.routines import _hydrology_common as common

    real = common.write_cog
    monkeypatch.setattr(common, "write_cog", lambda band, **kw: real(
        band, **{**kw, "output_dir": kw.get("output_dir") or str(tmp_path)}))


def _points(tmp_path, value, *, rows=10, cols=10, skip=(), quantity="bed_elevation_m",
            datum="NAVD88", **layer):
    """A lattice of soundings about 8 m by 11 m apart, ``value(i, j)`` each, minus the ``skip`` cells."""
    features = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [_LON + j * _STEP, _LAT + i * _STEP]},
         "properties": {quantity: value(i, j), "vertical_datum": datum}}
        for i in range(rows) for j in range(cols) if (i, j) not in skip]
    path = tmp_path / "soundings.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return LayerURI(layer_id="soundings", name="channel soundings", layer_type="vector", uri=str(path),
                    quantity=quantity.removesuffix("_m") if quantity.startswith("depth") else quantity,
                    vertical_datum=datum, **layer)


def _water(west=-122.6705, east=-122.6685, south=45.5195, north=45.5215):
    return {"type": "Polygon", "coordinates": [[[west, south], [east, south], [east, north], [west, north],
                                                [west, south]]]}


def _bands(layer):
    with rasterio.open(layer.uri) as src:
        return src.read(1), src.read(2).astype("uint8")


def test_a_points_layer_becomes_a_filled_raster_bed(tmp_path):
    holed = {(i, j) for i in range(4, 6) for j in range(4, 6)}
    layer = _points(tmp_path, lambda i, j: 10.0 + j, skip=holed)
    token = bind_notes()
    try:
        grid = grid_soundings(layer)
        laid = bed(interpolate_surface(grid, region=_water(), algorithm="inverse_distance", max_distance=100),
                   frame="NAVD88", water=_water())
    finally:
        said = drain_notes(token)
    assert laid.kind == RASTER
    values, won = _bands(laid.source)
    assert (won == FILLED).any() and np.isfinite(values[won == FILLED]).all()
    assert np.nanmin(values) >= 10.0 and np.nanmax(values) <= 19.0
    assert any("100 soundings" in line or "96 soundings" in line for line in said), said
    assert any("channel soundings" in line and "cell" in line for line in said)


def test_soundings_of_depth_are_flipped_like_a_depth_raster(tmp_path):
    from trid3nt.routines.to_datum import to_datum
    from trid3nt.routines.to_elevation import to_elevation

    layer = _points(tmp_path, lambda i, j: 5.0, quantity="depth_below_datum_m", datum="CRD",
                    datum_offset_m=1.6093, datum_offset_frame="NAVD88", units="m")
    laid = bed(to_elevation(to_datum(grid_soundings(layer), 'NAVD88')), frame="NAVD88")
    with rasterio.open(laid.source.uri) as src:
        values = src.read(1)
    measured = values[np.isfinite(values)]
    assert measured.size and np.allclose(measured, 1.6093 - 5.0, atol=1e-4)
    assert laid.source.vertical_datum == "NAVD88"


def test_soundings_past_the_reach_leave_a_wet_hole(tmp_path):
    layer = _points(tmp_path, lambda i, j: 3.0, rows=2, cols=2)
    gridded = grid_soundings(layer)
    painted = interpolate_surface(gridded, region=_water(), algorithm="inverse_distance", max_distance=1)
    with pytest.raises(UserInputError) as refused:
        bed(painted, frame="NAVD88", water=_water())
    assert refused.value.error_code == "BED_WET_HOLE"
    assert "interpolation link" in str(refused.value)


def test_points_listed_before_a_raster_win_where_they_measured(tmp_path):
    layer = _points(tmp_path, lambda i, j: 3.0, rows=4, cols=4)
    terrain = np.tile(np.linspace(0.0, 20.0, 60, dtype="float32"), (60, 1))
    handle, path = tempfile.mkstemp(suffix=".tif", prefix="trid3nt_terrain_", dir=tmp_path)
    os.close(handle)
    with rasterio.open(path, "w", driver="GTiff", height=60, width=60, count=1, dtype="float32",
                       crs="EPSG:4326", nodata=float("nan"),
                       transform=from_origin(_LON - 0.001, _LAT + 0.003, 0.0001, 0.0001)) as out:
        out.write(terrain, 1)
    raster = LayerURI(layer_id="terrain", name="terrain", layer_type="raster", uri=path,
                      vertical_datum="NAVD88")
    laid = merge_surfaces(grid_soundings(layer), other=raster, frame="NAVD88",
                          region=_water(-122.671, -122.667, 45.519, 45.523))
    values, won = _bands(laid)
    assert (won == 0).any() and np.allclose(values[won == 0], 3.0)
    assert (won == 1).any() and values[won == 1].max() > 15.0


def test_each_sounding_is_counted_in_the_unit_its_own_point_states(tmp_path, monkeypatch):
    """A survey's points state their unit beside the value; the grid lays metres, every point converted by its own word."""
    from trid3nt.sources._router.registration import get_spec

    spec = get_spec("usace.ehydro.survey_data")
    monkeypatch.setattr("trid3nt.inputs.fields.produced_by", lambda _layer: (spec.name, dict(spec.fields)))
    features = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [_LON + j * _STEP, _LAT]},
         "properties": {"Z_depth": depth, "elevationUOM": unit, "elevationDatum": "NAVD88"}}
        for j, (depth, unit) in enumerate([(10.0, "usSurveyFoot"), (10.0, "usSurveyFoot"), (3.048, "meter"), (3.048, "meter")])]
    path = tmp_path / "survey.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    layer = LayerURI(layer_id="survey", name="survey", layer_type="vector", uri=str(path), quantity="depth_below_datum",
                     vertical_datum="NAVD88", metadata_uri="s3://b/k.json")
    gridded = grid_soundings(layer)
    with rasterio.open(gridded.uri) as src:
        values = src.read(1)
    held = values[np.isfinite(values)]
    assert held.size == 4 and sorted(set(np.round(held, 3))) == [3.048]
    assert gridded.metadata_uri == "s3://b/k.json" and gridded.vertical_datum == "NAVD88"


def _fetched_survey(tmp_path, monkeypatch):
    """A layer fetched through the router's own route: the executor stood in by a recorded package's points, no registry active."""
    from trid3nt.sources._router import router
    from trid3nt.sources._router import registration
    from trid3nt.sources._router.executors import features
    from trid3nt.sources._router.executors.vector_fgb import features_to_fgb_bytes
    import geopandas as gpd

    spec = registration.get_spec("usace.ehydro.survey_data")
    recorded = gpd.read_file(__import__("pathlib").Path(__file__).parents[1] / "fixtures" / "ehydro"
                             / "SP_01_SPH_20261015_CS_2026_180_HF_SurveyPoint_head20.fgb")
    # The recorded head holds one place twenty times: its fields stay as published, the soundings are laid along a line.
    data = features_to_fgb_bytes(
        [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [-82.45 + i * 1e-4, 42.95]}, "properties": p}
         for i, p in enumerate(recorded.drop(columns="geometry").to_dict("records"))], spec, {})
    monkeypatch.setattr(features, "execute", lambda _spec, _params: data)
    return router.route(spec, {"bbox": (-82.5, 42.9, -82.4, 43.0)})


def test_a_fetched_survey_grids_with_no_registry_active_by_the_map_its_sidecar_names(tmp_path, monkeypatch):
    """The router records the source in the layer's provenance sidecar, so the publisher's Z_depth and elevationUOM are found
    outside a daemon dispatch."""
    from trid3nt.render import uri_registry
    from trid3nt.sources.metadata import producer, sidecar

    assert uri_registry._ACTIVE_REGISTRY.get() is None
    c = case(tmp_path / "case")
    with c.bound():
        layer = _fetched_survey(tmp_path, monkeypatch)
        assert layer.metadata_uri and producer(layer) == "usace.ehydro.survey_data"
        assert sidecar(layer)["source"] == "usace.ehydro.survey_data"
        gridded = grid_soundings(layer)
        with rasterio.open(gridded.uri) as src:
            values = src.read(1)
    held = values[np.isfinite(values)]
    assert held.size and gridded.quantity == "depth_below_datum" and gridded.metadata_uri == layer.metadata_uri
    # usSurveyFoot depths read as metres: 5-50 ft is a few metres, not tens.
    assert held.max() < 20.0


def test_the_same_survey_grids_through_a_chain_whose_value_carries_the_pointer_back(tmp_path, monkeypatch):
    import asyncio

    from trid3nt import find
    from trid3nt.inputs.input import Input
    from trid3nt.inputs.slots import BED
    from trid3nt.runtime import fill
    from trid3nt.runtime.chains import Chains

    c = case(tmp_path / "case")
    with c.bound():
        layer = _fetched_survey(tmp_path, monkeypatch)
        root = find("terrain").fetch("usace.ehydro.survey_data").pipe(grid_soundings)
        row = Input(BED, name="bed").find("terrain")
        env = fill._Env(run={"vertical_frame": "NAVD88"}, data={})

        async def context(*args):
            return {}

        async def request(env, head, pinned, options, old, **kwargs):
            return {"source": pinned, "request": {}, "source_version": "test", "rank": 1, "count": 1}

        async def fetched(*args):
            return layer

        for name, fn in (("_chain_context", context), ("_chain_request", request), ("_chain_fetch", fetched)):
            monkeypatch.setattr(fill, name, fn)
        monkeypatch.setattr(fill, "_chain_feedback", lambda *args: None)
        scratch = c.root / "cache" / "chain"
        scratch.mkdir(parents=True)
        gridded = asyncio.run(Chains(c.lock, "model", {"bed": root}, {}, scratch).resolve(env, row, root))
        value = gridded.source if hasattr(gridded, "source") else gridded
    with c.bound(), rasterio.open(c.path(value.uri)) as src:
        held = src.read(1)
    held = held[np.isfinite(held)]
    assert held.size and held.max() < 20.0
