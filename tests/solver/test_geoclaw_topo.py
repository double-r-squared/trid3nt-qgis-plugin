"""The Topography composite: bed surfaces as topotype-3 lon/lat topofiles.

Offline. Every raster here is SYNTHETIC and exists to verify the plumbing only - the
extents, the registration, the offset path and the coverage rule; none is a bed and
none is a deliverable. Pinned: each surface becomes one topofile Clawpack's own reader
returns with the same extent and values, one TOPO_TOPOFILES row in the written
topo.data, and the union of the files - never one file - is what must cover the level-1
box; a surface on another zero needs its measured offset, a node nothing measured
refuses, and TOPO_TOPOFILES stated beside the composite refuses by name.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from trid3nt.inputs.user_input import UserInputError
from trid3nt.engines.geoclaw.authoring.rundata import serialize
from trid3nt.engines.geoclaw.authoring.staged_check import (
    check_staged_run,
)
from trid3nt.engines.geoclaw.errors import GeoclawError
from trid3nt.engines.geoclaw.modules import GEO
from trid3nt.runtime.sheet import fill

_AUTHORING = Path(__file__).with_name("test_geoclaw_authoring.py")
_spec = importlib.util.spec_from_file_location("geoclaw_authoring_sheet", _AUTHORING)
_chile = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_chile)

#: SYNTHETIC (verification only): chile2010's level-1 box is (-120, -60) x (-60, 0).
_NO_TOPO = {k: v for k, v in _chile._CHILE.items() if k != "TOPO_TOPOFILES"}


def _raster(path: Path, west, north, cell, rows, cols, fill_value=None, crs="EPSG:4326"):
    """SYNTHETIC elevations: a ramp in x so a read-back can tell a shifted or flipped grid."""
    values = (np.arange(cols, dtype="float32")[None, :] * np.ones((rows, 1), "float32")
              + np.arange(rows, dtype="float32")[:, None] * 1000.0)
    if fill_value is not None:
        values[0, 0] = fill_value
    with rasterio.open(path, "w", driver="GTiff", height=rows, width=cols, count=1,
                       dtype="float32", crs=crs, nodata=-9999.0,
                       transform=from_origin(west, north, cell, cell)) as dst:
        dst.write(np.where(np.isnan(values), -9999.0, values).astype("float32"), 1)
    return str(path)


def _ladder(tmp_path):
    """SYNTHETIC: a 2 degree surface over the whole box and a 1 degree one inside it."""
    coarse = _raster(tmp_path / "coarse.tif", -123.0, 3.0, 2.0, 33, 33)
    fine = _raster(tmp_path / "fine.tif", -80.0, -20.0, 1.0, 10, 10)
    return coarse, fine


def _sheet(run, surfaces, **over):
    return fill(GEO, produced={"vertical_frame": "NAVD88", **run},
                **{**_NO_TOPO, "Topography": surfaces, **over})


def _staged_dtopo(rundir: Path) -> None:
    rundir.mkdir(parents=True, exist_ok=True)
    (rundir / "dtopo_usgs100227.tt3").write_bytes(b"staged dtopography\n")


def _written(tmp_path, run, surfaces, **over):
    rundir = tmp_path / "run"
    _staged_dtopo(rundir)
    sheet = _sheet(run, surfaces, **over)
    return rundir, sheet, serialize(sheet, rundir)


def _read(path: Path):
    from clawpack.geoclaw.topotools import Topography

    topo = Topography()
    topo.read(str(path), 3)
    return topo


def test_two_surfaces_become_two_topofiles_clawpack_reads_back(tmp_path):
    coarse, fine = _ladder(tmp_path)
    run = {"coarse": coarse, "fine": fine}

    rundir, sheet, written = _written(
        tmp_path, run, [{"surface": "coarse"}, {"surface": "fine"}])

    assert sheet.filled["TOPO_TOPOFILES"].value == [[3, "topo_01.tt3"], [3, "topo_02.tt3"]]
    assert "topo.data" in written["written"]
    first, second = _read(rundir / "topo_01.tt3"), _read(rundir / "topo_02.tt3")
    assert (first.x[0], first.x[-1]) == pytest.approx((-122.0, -58.0))
    assert (first.y[0], first.y[-1]) == pytest.approx((-62.0, 2.0))
    assert (second.x[0], second.x[-1]) == pytest.approx((-79.5, -70.5))
    assert (second.y[0], second.y[-1]) == pytest.approx((-29.5, -20.5))
    with rasterio.open(fine) as src:
        expect = src.read(1)[::-1]
    assert np.allclose(second.Z, expect, atol=1e-3)
    text = (rundir / "topo.data").read_text()
    assert "topo_01.tt3" in text and "topo_02.tt3" in text
    assert "xllcenter" in (rundir / "topo_01.tt3").read_text()


def test_the_written_topo_set_parses_back_through_the_staged_check(tmp_path):
    coarse, fine = _ladder(tmp_path)
    rundir, sheet, written = _written(
        tmp_path, {"coarse": coarse, "fine": fine},
        [{"surface": "coarse"}, {"surface": "fine"}])

    read = check_staged_run(rundir, sheet=sheet, written=written["written"])

    assert "TOPO_TOPOFILES" in read["checked"]


def test_a_fine_surface_inside_a_coarse_one_passes_and_a_gap_refuses(tmp_path):
    coarse, fine = _ladder(tmp_path)
    _written(tmp_path, {"coarse": coarse, "fine": fine},
             [{"surface": "coarse"}, {"surface": "fine"}])
    short = _raster(tmp_path / "short.tif", -121.0, 1.0, 2.0, 31, 20)

    with pytest.raises(GeoclawError) as caught:
        _written(tmp_path / "gap", {"short": short, "fine": fine},
                 [{"surface": "short"}, {"surface": "fine"}])

    assert caught.value.error_code == "GEOCLAW_TOPO_COVERAGE"
    text = str(caught.value)
    assert "topofile 1 spans x -120..-82" in text and "topofile 2" in text
    assert "short by 24 deg (12 cells of topofile 1's own 2 deg)" in text


def test_a_surface_alone_inside_the_box_refuses(tmp_path):
    _, fine = _ladder(tmp_path)

    with pytest.raises(GeoclawError) as caught:
        _written(tmp_path, {"fine": fine}, [{"surface": "fine"}])

    assert caught.value.error_code == "GEOCLAW_TOPO_COVERAGE"


def test_topofiles_stated_beside_topography_refuses_by_name(tmp_path):
    coarse, _ = _ladder(tmp_path)

    with pytest.raises(GeoclawError) as caught:
        _sheet({"coarse": coarse}, [{"surface": "coarse"}],
               TOPO_TOPOFILES=[[2, "etopo10min120W60W60S0S.asc"]])

    assert caught.value.error_code == "GEOCLAW_TOPOGRAPHY_TOPOFILES_STATED"
    assert "TOPO_TOPOFILES" in str(caught.value)


def test_a_run_naming_no_frame_refuses_rather_than_assuming_one(tmp_path):
    coarse, _ = _ladder(tmp_path)

    with pytest.raises(GeoclawError) as caught:
        fill(GEO, produced={"coarse": coarse}, Topography=[{"surface": "coarse"}],
             **_NO_TOPO)

    assert caught.value.error_code == "GEOCLAW_TOPOGRAPHY_FRAME_UNSTATED"


def _egm(path):
    return {"uri": path, "vertical_datum": "EGM2008 (metres, positive up)",
            "name": "synthetic egm2008 surface"}


@pytest.mark.parametrize('template_name', ['geoclaw_tsunami_inundation', 'geoclaw_storm_surge'])
def test_coarse_topography_is_a_default_etopo_data_link(template_name, tmp_path):
    from trid3nt import case
    from trid3nt.inputs.chain import Link

    model = case(tmp_path).model(template_name)
    row = model._workflow.input('deep_bed')
    assert row.is_row and isinstance(row.default, Link)
    assert row.default.action == 'noaa.ncei.etopo_2022'
    assert row.default.args['surface'] == 'relief'
    assert model._chains['deep_bed'] is row.default


@pytest.mark.parametrize('template_name', ['geoclaw_tsunami_inundation', 'geoclaw_storm_surge'])
def test_a_stated_coarse_surface_supersedes_the_default_link(template_name, tmp_path):
    from trid3nt import case

    model = case(tmp_path).model(template_name, deep_bed='my-survey.tif')
    assert model._workflow.input('deep_bed').is_row
    assert 'deep_bed' not in model._chains
    assert model._wire()['deep_bed'] == 'my-survey.tif'


def test_a_link_region_references_the_models_extent_declaration(tmp_path):
    from trid3nt import case, find

    model = case(tmp_path).model('geoclaw_tsunami_inundation')
    model.deep_bed = find('bathymetry', region=model.inputs.extent).fetch('noaa.ncei.etopo_2022')
    model.extent = [-120, -60, -60, 0]
    assert model._chains['deep_bed'].head.options['region'].name == 'extent'

    from trid3nt.errors import DeclarationError
    other = case(tmp_path / 'other').model('geoclaw_tsunami_inundation')
    with pytest.raises(DeclarationError, match='another model'):
        model.deep_bed = find('bathymetry', region=other.inputs.extent).fetch('noaa.ncei.etopo_2022')


def test_topofiles_cover_a_level1_cell_beyond_the_grid():
    from types import SimpleNamespace
    from trid3nt.engines.geoclaw.authoring.grid import check_topofiles

    artifact = SimpleNamespace(mode='claw_grid', probes={'claw_grid': {
        'lower': [0, 0], 'upper': [10, 10], 'level1_cell_deg': [1, 1]}})
    header = {'xll': 0, 'yll': 0, 'cellsize': 1, 'ncols': 11, 'nrows': 11, 'registration': 'centre'}
    with pytest.raises(GeoclawError) as refused:
        check_topofiles(artifact, [header])
    assert refused.value.error_code == 'GEOCLAW_TOPO_COVERAGE'


@pytest.mark.parametrize('mode', ['auto', 'decline', 'referenced'])
def test_a_coarse_surface_plan_writes_the_ranked_datum_move(monkeypatch, tmp_path, mode):
    from trid3nt import case, find
    from trid3nt.engines.geoclaw.workflow import GeoclawWorkflow
    from trid3nt.runtime import fill as runtime_fill
    from trid3nt.runtime.workflow import Deck
    from trid3nt.workspace.model import Staged
    from trid3nt.assist import codegen
    from trid3nt.inputs import review
    from trid3nt_contracts.execution import LayerURI

    coarse, fine = _ladder(tmp_path)
    requests = []

    async def fetch(env, row, source, request):
        assert source == 'noaa.ncei.etopo_2022'
        assert request['surface'] == 'relief'
        requests.append(request)
        west, south, east, north = request['bbox']
        assert west <= -120 and south <= -60 and east >= -60 and north >= 0, request['bbox']
        return LayerURI(layer_id='etopo', name='synthetic relief', uri=coarse, layer_type='raster',
                        units='m', quantity='elevation', vertical_datum='EGM2008',
                        datum_offset_m=2.5, datum_offset_frame='NAVD88')

    monkeypatch.setattr(runtime_fill, '_chain_fetch', fetch)
    async def prepare(self, state):
        surface = await runtime_fill.read(runtime_fill.production(state), 'deep_bed')
        _written(tmp_path / 'plan-output', {'deep': surface}, [{'surface': 'deep'}])
        return Deck(state, run_id='SYNTHETIC', staged={'inputs': []})

    monkeypatch.setattr(GeoclawWorkflow, 'prepare', prepare)
    monkeypatch.setattr('trid3nt.workspace.model._staged', lambda *_a, **_k: Staged('SYNTHETIC', {}, 'deck'))
    monkeypatch.setattr(codegen, '_check', lambda source: ('deck', None))
    if mode == 'decline':
        async def decline(**_kwargs):
            return review.ReviewOutcome(False, [], {})
        monkeypatch.setattr(review, 'gate_input_review', decline)
    ring = [[-80, -30], [-70, -30], [-70, -20], [-80, -20]]
    model = case(tmp_path / 'case', strict=True).model(
        'geoclaw_tsunami_inundation', seed=[-75, -25],
        source=[-120, -60, -60, 0], approach=[-120, -60, -60, 0], domain=ring,
        bed=fine, vertical_frame='NAVD88', GEO_SEA_LEVEL=0)
    if mode == 'referenced':
        model.deep_bed = find('bathymetry', region=model.inputs.extent).fetch('noaa.ncei.etopo_2022', surface='relief')
    model.extent = [-120, -60, -60, 0]
    planned = model.run(plan=True)
    if mode == 'decline':
        assert planned.code == 'BED_INVALID' and 'to_datum' in planned.sentence
        assert not (model._case.root / 'case.py').exists()
        return
    assert planned.form.ready, planned
    script = (model._case.root / 'case.py').read_text()
    assert 'm.deep_bed' in script and 'find(' in script and 'noaa.ncei.etopo_2022' in script
    assert '.pipe(_trid3nt_to_datum' in script and '# rank 1 of 1:' in script
    west, south, east, north = requests[0]['bbox']
    assert west <= -120 and south <= -60 and east >= -60 and north >= 0
    graph = model._case.lock.data['chains']['models']['geoclaw_tsunami_inundation']['links']
    pinned = next(row for row in graph.values() if row['kind'] == 'fetch' and row['source'] == 'noaa.ncei.etopo_2022')
    assert pinned['request']['bbox'] == requests[0]['bbox']
    assert west < -120 and south < -60 and east > -60 and north > 0
    from trid3nt.assist.source import Source

    path = model._case.root / 'case.py'
    before = len(requests)
    replay = Source(path, path.read_bytes(), path.read_bytes()).model('geoclaw_tsunami_inundation').run(plan=True)
    assert replay.form.ready, replay
    assert len(requests) == before


def test_a_surface_on_another_zero_without_its_offset_refuses_by_name(tmp_path):
    coarse, _ = _ladder(tmp_path)

    with pytest.raises(UserInputError) as caught:
        _sheet({"coarse": _egm(coarse)}, [{"surface": "coarse"}])

    assert "EGM2008" in str(caught.value) and "NAVD88" in str(caught.value)
    assert "to_datum" in str(caught.value)


def test_a_surface_on_another_zero_is_written_shifted_by_its_measured_offset(tmp_path, monkeypatch):
    from trid3nt.routines import _hydrology_common
    from trid3nt.routines.to_datum import to_datum

    coarse, _ = _ladder(tmp_path)
    # SYNTHETIC offset, verification only: the record shape a vertical-datum fetch returns.
    offset = {"offset_m": 2.5, "from_frame": "egm2008", "to_frame": "navd88",
              "source": "synthetic test record"}

    write = _hydrology_common.write_cog
    monkeypatch.setattr(_hydrology_common, 'write_cog', lambda band, **kwargs:
                        write(band, **{**kwargs, 'output_dir': str(tmp_path)}))
    source = {**_egm(coarse), 'quantity': 'elevation', 'units': 'm'}
    shifted = to_datum(source, 'NAVD88', offset=offset)
    rundir, _, _ = _written(tmp_path, {"coarse": shifted}, [{"surface": "coarse"}])

    with rasterio.open(coarse) as src:
        raw = src.read(1)[::-1]
    assert np.allclose(_read(rundir / "topo_01.tt3").Z, raw + 2.5, atol=1e-3)


def test_topography_rejects_the_removed_offset_field(tmp_path):
    coarse, _ = _ladder(tmp_path)
    with pytest.raises(GeoclawError) as refused:
        _sheet({'coarse': coarse}, [{'surface': 'coarse', 'offset': 2.5}])
    assert refused.value.error_code == 'GEOCLAW_TOPOGRAPHY_UNSTATED'


def test_a_node_nothing_measured_refuses_naming_the_count(tmp_path):
    holed = _raster(tmp_path / "holed.tif", -121.0, 1.0, 2.0, 31, 31, fill_value=np.nan)

    with pytest.raises(GeoclawError) as caught:
        _written(tmp_path, {"holed": holed}, [{"surface": "holed"}])

    assert caught.value.error_code == "GEOCLAW_TOPO_NODATA"
    assert "1 of 961" in str(caught.value)


def test_a_projected_surface_is_written_in_lon_lat(tmp_path):
    from pyproj import Transformer

    to_m = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)
    west, south = to_m.transform(-124.0, -64.0)
    east, north = to_m.transform(-56.0, 4.0)
    cell = 20_000.0
    cols, rows = int((east - west) // cell) + 1, int((north - south) // cell) + 1
    projected = _raster(tmp_path / "merc.tif", west, north, cell, rows, cols,
                        crs="EPSG:3857")

    rundir, _, _ = _written(tmp_path, {"merc": projected}, [{"surface": "merc"}])

    topo = _read(rundir / "topo_01.tt3")
    assert topo.x[0] < -120.0 < -60.0 < topo.x[-1]
    assert -90.0 < topo.y[0] < topo.y[-1] < 90.0
    assert abs(topo.delta[0] - topo.delta[1]) < 1e-8 * topo.delta[0]


def test_a_depth_in_metres_is_no_surface(tmp_path):
    with pytest.raises(GeoclawError) as caught:
        _sheet({}, [{"surface": 20.0}])

    assert caught.value.error_code == "GEOCLAW_TOPOGRAPHY_DEPTH"


def test_a_utm_surface_loses_only_the_corner_wedges_its_reprojection_leaves(tmp_path):
    from pyproj import Transformer

    # SYNTHETIC UTM 10N grid, verification only: rotated in lon/lat, so its lon/lat bounds hold wedges.
    utm = _raster(tmp_path / "utm.tif", 380_000.0, 5_300_000.0, 5_000.0, 60, 60,
                  crs="EPSG:32610")
    rundir, _, _ = _written(
        tmp_path, {"utm": utm}, [{"surface": "utm"}],
        CLAW_LOWER=[-123.0, 46.0], CLAW_UPPER=[-122.0, 47.0], CLAW_NUM_CELLS=[10, 10])

    topo = _read(rundir / "topo_01.tt3")
    back = Transformer.from_crs("EPSG:4326", "EPSG:32610", always_xy=True)
    corners = [back.transform(x, y) for x in (topo.x[0], topo.x[-1])
               for y in (topo.y[0], topo.y[-1])]
    assert all(380_000.0 <= cx <= 680_000.0 and 5_000_000.0 <= cy <= 5_300_000.0
               for cx, cy in corners)
    assert not np.isnan(topo.Z).any()


# SYNTHETIC lon/lat tile standing in for an ETOPO tile (15 arcsecond cells, a smooth ramp): verification only.
_ETOPO_CELL = 15.0 / 3600.0


def _etopo_like_tile(path: Path) -> str:
    rows = cols = 3600
    values = (np.add.outer(np.linspace(0.0, 1000.0, rows), np.linspace(0.0, 500.0, cols)) - 800.0).astype("float32")
    with rasterio.open(path, "w", driver="GTiff", height=rows, width=cols, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(-135.0, 50.0, _ETOPO_CELL, _ETOPO_CELL)) as dst:
        dst.write(values, 1)
    return str(path)


@pytest.mark.parametrize("box", [
    (-128.632, 44.8667, -123.368, 49.1333),
    (-124.6113, 46.3041, -123.9187, 47.2029),
    (-127.0, 45.0, -125.0, 47.0),
])
def test_a_surface_read_in_lon_lat_for_a_box_writes_a_topofile_whose_nodes_cover_it(tmp_path, box):
    from trid3nt.engines.geoclaw.authoring.grid import covered_by
    from trid3nt.engines.geoclaw.authoring.topo import _written as write_topofile
    from trid3nt.sources._tile_mosaic import mosaic

    tile = _etopo_like_tile(tmp_path / "tile.tif")
    grid, transform, crs, _ = mosaic([tile], "EPSG:4326", box, source="synthetic")
    read = tmp_path / "read.tif"
    with rasterio.open(read, "w", driver="GTiff", height=grid.shape[0], width=grid.shape[1], count=1,
                       dtype="float32", crs=crs, transform=transform, nodata=float("nan")) as dst:
        dst.write(grid, 1)

    header = write_topofile(str(read), tmp_path / "topo.tt3", "synthetic")

    covered_by(box[:2], box[2:], [header])


def test_a_projected_read_of_the_same_box_is_what_loses_its_edges(tmp_path):
    """The control: the same tile read onto its UTM zone and written back in lon/lat stops short of the box."""
    from trid3nt.engines.geoclaw.authoring.grid import covered_by
    from trid3nt.engines.geoclaw.authoring.topo import _written as write_topofile
    from trid3nt.sources._tile_mosaic import mosaic, own_utm

    box = (-128.632, 44.8667, -123.368, 49.1333)
    tile = _etopo_like_tile(tmp_path / "tile.tif")
    grid, transform, crs, _ = mosaic([tile], own_utm(box), box, source="synthetic")
    read = tmp_path / "read.tif"
    with rasterio.open(read, "w", driver="GTiff", height=grid.shape[0], width=grid.shape[1], count=1,
                       dtype="float32", crs=crs, transform=transform, nodata=float("nan")) as dst:
        dst.write(grid, 1)

    header = write_topofile(str(read), tmp_path / "topo.tt3", "synthetic")

    with pytest.raises(GeoclawError) as caught:
        covered_by(box[:2], box[2:], [header])
    assert caught.value.error_code == "GEOCLAW_TOPO_COVERAGE"


@pytest.mark.parametrize('template_name', ['geoclaw_tsunami_inundation', 'geoclaw_storm_surge'])
def test_the_topography_surfaces_are_read_in_lon_lat(template_name, tmp_path):
    from trid3nt import case

    workflow = case(tmp_path).model(template_name)._workflow

    assert dict(workflow.read_frames()) == {"deep_bed": "EPSG:4326", "bed": "EPSG:4326"}


def test_a_workflow_stating_no_ladder_states_no_frame(tmp_path):
    from trid3nt import case

    assert not dict(case(tmp_path).model('modflow_water_table')._workflow.read_frames())


def test_a_row_taking_a_crs_is_asked_in_the_frame_its_consumer_reads():
    from trid3nt.inputs.input import Input
    from trid3nt.runtime import fill
    from trid3nt.runtime.match import SourceChoice

    env = fill._Env(data={}, read_frames={"deep_bed": "EPSG:4326"})
    deep = Input(geometry="raster", name="deep_bed")
    other = Input(geometry="raster", name="other")

    etopo = SourceChoice(slot="deep_bed", data_class="bathymetry", picked="noaa.ncei.etopo_2022")
    assert fill._in_frame(env, deep, etopo, {"bbox": [0, 0, 1, 1]}) == {"bbox": [0, 0, 1, 1], "target_crs": "EPSG:4326"}
    assert "target_crs" not in fill._in_frame(env, other, etopo, {"bbox": [0, 0, 1, 1]})
    dem = SourceChoice(slot="deep_bed", data_class="terrain", picked="usgs.three_dep.one_3_arcsec")
    assert fill._in_frame(env, deep, dem, {"bbox": [0, 0, 1, 1]}) == {"bbox": [0, 0, 1, 1], "target_crs": "EPSG:4326"}
    glo = SourceChoice(slot="deep_bed", data_class="terrain", picked="copernicus.cop_dem_glo_30")
    assert "target_crs" not in fill._in_frame(env, deep, glo, {"bbox": [0, 0, 1, 1]})
