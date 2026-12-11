"""SYNTHETIC OFFLINE: shared Python values cross pipe and slot boundaries."""

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rioxarray  # noqa: F401
import xarray as xr
from affine import Affine
from shapely.geometry import LineString, Point

from trid3nt.inputs.link_values import kind_of, pipe_value


def _array():
    value = xr.DataArray(np.array([[1.0, np.nan], [3.0, 4.0]]), dims=('y', 'x'), name='bed')
    value = value.rio.write_crs(32610).rio.write_transform(Affine(10, 0, 500000, 0, -10, 5000020)).rio.write_nodata(np.nan)
    value.attrs.update(quantity='elevation', units='m', vertical_datum='NAVD88', reference_time='2025-01-01T00:00:00Z')
    return value


def _series():
    value = pd.Series([1.0, 2.0, 3.0, 4.0], index=pd.to_datetime(['2025-01-01T00:00Z', '2025-01-01T01:00Z', '2025-01-01T02:00Z', '2025-01-01T12:00Z']), name='level')
    value.attrs.update(quantity='water level', units='m', vertical_datum='NAVD88', reference_time='2025-01-01T00:00:00Z')
    return value


def test_pipe_receives_native_in_memory_values_and_copies_them(tmp_path):
    vector = gpd.GeoDataFrame({'role': ['outlet']}, geometry=[Point(500000, 5000000)], crs=32610)
    for value, expected in [(vector, 'vector'), (_array(), 'raster'), (_series(), 'series')]:
        assert kind_of(value) == expected
        result = pipe_value(value, expected, tmp_path)
        assert type(result) is type(value) and result is not value
    assert kind_of(Point(-122.0, 45.0)) == 'vector'
    assert pipe_value(Point(-122.0, 45.0), 'vector', tmp_path).crs.to_epsg() == 4326


def test_vector_slots_accept_geo_interface_projected_frames_and_paths(tmp_path):
    from trid3nt.inputs.geometry import read_geometry_doc
    from trid3nt.inputs.shape import shape

    frame = gpd.GeoDataFrame({'role': ['outlet']}, geometry=[LineString([(500000, 5000000), (500010, 5000010)])], crs=32610)
    frame.attrs.update(quantity='boundary', units='m', vertical_datum='NAVD88', reference_time='2025-01-01T00:00:00Z')
    original = frame.to_crs(4326).geometry[0]
    path = tmp_path / 'line.gpkg'
    frame.to_file(path, driver='GPKG')
    for source in (frame, path):
        doc = read_geometry_doc(source)
        row = shape(source).features['features'][0]
        assert row['properties']['role'] == 'outlet'
        assert np.allclose(row['geometry']['coordinates'], original.coords)
        assert doc['type'] == 'FeatureCollection'
        if source is frame:
            assert {key: doc[key] for key in frame.attrs} == frame.attrs
    assert shape(LineString([(-122, 45), (-121, 46)])).features['features'][0]['geometry']['type'] == 'LineString'


def test_raster_slot_accepts_an_in_memory_array_and_preserves_metadata(tmp_path):
    from trid3nt import case
    from trid3nt.inputs.bed import bed

    original = _array()
    c = case(tmp_path / 'case')
    with c.bound():
        held = bed(original, frame='NAVD88')
        assert held.source.quantity == 'elevation'
        assert held.source.units == 'm' and held.source.vertical_datum == 'NAVD88'
        with rioxarray.open_rasterio(c.path(held.source.uri), masked=True) as restored:
            np.testing.assert_allclose(restored.values[0], original.values, equal_nan=True)
            assert restored.rio.crs == original.rio.crs


def test_series_ingestion_keeps_selected_time_and_rejects_gaps():
    from trid3nt.inputs.observation import observation
    from trid3nt.inputs.rain import rain

    series = _series()
    found = observation(series.iloc[:3], to_units='m', to_datum='NAVD88', at='2025-01-01T01:30:00Z')
    assert found.value == 2 and found.sampled.startswith('2025-01-01T01:00')
    assert found.units == 'm' and found.datum == 'NAVD88'
    series.attrs['units'] = 'mm'
    with pytest.raises(Exception, match='hole|regular'):
        rain(series)


def test_pipe_refuses_unknown_mesh_and_run_kinds_by_name(tmp_path):
    from trid3nt.errors import DeclarationError

    for kind in ('mesh', 'run', 'scalar'):
        with pytest.raises(DeclarationError, match=kind):
            pipe_value({'value': 3}, kind, tmp_path)


def test_pathlike_raster_and_series_slot_keep_metadata(tmp_path):
    from trid3nt import case
    from trid3nt.inputs.bed import bed
    from trid3nt.inputs.link_values import slot_value

    raster = _array()
    path = tmp_path / 'bed.tif'
    raster.rio.to_raster(path)
    class RasterPath:
        def __fspath__(self):
            return str(path)

    assert kind_of(RasterPath()) == 'raster'
    with case(tmp_path / 'case').bound():
        assert bed(path, frame='NAVD88').source is not None
    series = _series()
    record = slot_value('pandas_series', series, {}, lambda name: Path(name))
    assert record['reference_time'] == '2025-01-01T00:00:00Z'
    assert record['time'][3].startswith('2025-01-01T12:00')


@pytest.mark.asyncio
async def test_point_and_extent_accept_projected_frames_and_pathlike(tmp_path):
    from trid3nt.inputs.extent import extent
    from trid3nt.inputs.point import point

    projected = gpd.GeoDataFrame({'name': ['gauge']}, geometry=[Point(-122, 45)], crs=4326).to_crs(32610)
    expected = await point((-122, 45))
    actual = await point(projected)
    assert actual.lon == pytest.approx(expected.lon) and actual.lat == pytest.approx(expected.lat)
    geometry = gpd.GeoDataFrame(geometry=[LineString([(-122, 45), (-121.9, 45.1)])], crs=4326).to_crs(32610)
    path = tmp_path / 'bounds.gpkg'
    geometry.to_file(path, driver='GPKG')
    for value in (geometry, path):
        result = await extent(value)
        assert result.bbox == pytest.approx((-122, 45, -121.9, 45.1))


def test_pipe_refuses_a_scalar_hidden_in_json(tmp_path):
    from trid3nt.errors import DeclarationError

    with pytest.raises(DeclarationError, match='scalar'):
        pipe_value(4.0, 'json', tmp_path)


def _raster_identity(value):
    assert isinstance(value, xr.DataArray)
    assert value.attrs['vertical_datum'] == 'NAVD88' and value.attrs['units'] == 'm'
    return value


def test_sdk_pipe_roundtrip_on_fetched_raster(monkeypatch, tmp_path):
    from trid3nt import case, find
    from trid3nt.runtime import fill
    from trid3nt_contracts.execution import LayerURI
    from tests.sdk.test_coverage import _DYE, _spotty
    from tests.sdk.test_fill_deck import _planned

    _planned(monkeypatch)
    path = _spotty(tmp_path / 'bed.tif', hole=(slice(0, 0), slice(0, 0)))
    async def fetch(*_args):
        return LayerURI(layer_id='bed', name='survey', uri=path, layer_type='raster',
                        units='m', quantity='elevation', vertical_datum='NAVD88')
    monkeypatch.setattr(fill, '_chain_fetch', fetch)
    m = case(tmp_path / 'model').model('telemac_dye_release', **_DYE)
    m.bed = find('terrain').fetch('usgs.three_dep.one_3_arcsec').pipe(_raster_identity)
    plan = m.run(plan=True)
    assert plan.form.ready, plan.form.refusal
    assert plan.form.verdicts['bed'].value.source['vertical_datum'] == 'NAVD88'


def test_bed_refuses_an_unselected_time_dimension(tmp_path):
    from trid3nt import case
    from trid3nt.inputs.bed import bed

    cube = _array().expand_dims(time=pd.to_datetime(['2025-01-01', '2025-01-02']))
    with case(tmp_path / 'case').bound(), pytest.raises(Exception, match='select|band|time'):
        bed(cube, frame='NAVD88')


def test_pipe_series_roundtrip_preserves_missing_samples(tmp_path):
    from trid3nt import case
    from trid3nt.workspace.link_lock import Values

    value = _series()
    value.iloc[1] = np.nan
    store = Values(case(tmp_path / 'case').lock, tmp_path)
    restored = store.decode(store.encode(value))
    assert np.isnan(restored.iloc[1])
    assert restored.index.equals(value.index) and restored.attrs == value.attrs
    assert pipe_value(restored, 'series', tmp_path).equals(restored)


def test_sdk_model_accepts_a_stated_dataarray_bed(monkeypatch, tmp_path):
    from trid3nt import case
    from tests.sdk.test_coverage import _DYE, _spotty
    from tests.sdk.test_fill_deck import _planned

    _planned(monkeypatch)
    path = _spotty(tmp_path / 'stated.tif', hole=(slice(0, 0), slice(0, 0)))
    with rioxarray.open_rasterio(path, masked=True) as src:
        value = src.squeeze('band', drop=True).load()
    value.attrs.update(quantity='elevation', units='m', vertical_datum='NAVD88')
    m = case(tmp_path / 'case').model('telemac_dye_release', **_DYE, bed=value)
    result = m.run(plan=True)
    assert result.form.ready, result.form.refusal
    assert result.form.verdicts['bed'].value.source.vertical_datum == 'NAVD88'


def test_pipe_raster_requires_selecting_time_before_bed(tmp_path):
    from trid3nt import case
    from trid3nt.workspace.link_lock import Values

    cube = _array().expand_dims(time=pd.to_datetime(['2025-01-01', '2025-01-02']))
    store = Values(case(tmp_path / 'case').lock, tmp_path)
    row = store.encode(cube)
    with pytest.raises(Exception, match='select|time'):
        store.decode(row, slot=True)


def test_pipe_reads_a_custom_pathlike_raster(tmp_path):
    path = tmp_path / 'source.tif'
    _array().rio.to_raster(path)

    class RasterPath:
        def __fspath__(self):
            return str(path)

    read = pipe_value(RasterPath(), 'raster', tmp_path)
    assert read.rio.crs.to_epsg() == 32610
    np.testing.assert_allclose(read.values[0], _array().values, equal_nan=True)


@pytest.mark.asyncio
async def test_extent_accepts_a_georeferenced_raster_and_its_path(tmp_path):
    from pyproj import Transformer
    from trid3nt.inputs.extent import extent

    array = _array()
    path = tmp_path / 'extent.tif'
    array.rio.to_raster(path)
    transform = Transformer.from_crs(32610, 4326, always_xy=True)
    west, south = transform.transform(500000, 5000000)
    east, north = transform.transform(500020, 5000020)
    for value in (array, path):
        result = await extent(value)
        assert result.bbox == pytest.approx((west, south, east, north), abs=0.001)


def test_vector_uri_column_is_data_not_a_layer_handle(tmp_path):
    vector = gpd.GeoDataFrame({'uri': ['station-1']}, geometry=[Point(-122, 45)], crs=4326)
    result = pipe_value(vector, 'vector', tmp_path)
    assert list(result['uri']) == ['station-1'] and result.geometry[0].equals(vector.geometry[0])


@pytest.mark.parametrize('kind', ['array', 'series', 'vector'])
def test_stated_value_version_depends_on_all_scientific_data(tmp_path, kind):
    from trid3nt import case

    if kind == 'array':
        first = xr.DataArray(np.zeros((100, 100)), dims=('y', 'x')).rio.write_crs(4326)
        second = first.copy(deep=True)
        second.values[50, 50] = 1
    elif kind == 'series':
        first = pd.Series(np.zeros(100), index=pd.date_range('2025-01-01', periods=100, freq='h'))
        second = first.copy(deep=True)
        second.iloc[50] = 1
    else:
        first = gpd.GeoDataFrame({'value': np.zeros(100)}, geometry=[Point(-122, 45)] * 100, crs=4326)
        second = first.copy(deep=True)
        second.loc[50, 'value'] = 1
    assert str(first) == str(second)
    model = case(tmp_path / 'case').model('telemac_dye_release')
    model.bed = first
    before = model.version
    model.bed = second
    assert model.version != before


@pytest.mark.parametrize('kind', ['frame', 'geometry', 'path'])
def test_bed_refuses_vector_soundings_until_gridded(tmp_path, kind):
    from trid3nt.inputs.bed import bed
    from trid3nt.inputs.user_input import UserInputError

    frame = gpd.GeoDataFrame({'depth': [3]}, geometry=[Point(-122, 45)], crs=4326)
    path = tmp_path / 'survey.gpkg'
    frame.to_file(path, driver='GPKG')
    value = {'frame': frame, 'geometry': frame.geometry[0], 'path': path}[kind]
    with pytest.raises(UserInputError, match='grid_soundings'):
        bed(value, frame='NAVD88')


def test_soil_bundle_accepts_georeferenced_dataarrays(tmp_path):
    from trid3nt import case
    from trid3nt.inputs.soil import soil

    expected = {'green_ampt_hydraulic_conductivity': 'cm/h', 'green_ampt_wetting_front_suction': 'cm',
                'green_ampt_porosity': 'cm3/cm3', 'green_ampt_effective_porosity': 'cm3/cm3'}
    layers = {name: _array().assign_attrs(units=unit, quantity=name) for name, unit in expected.items()}
    with case(tmp_path / 'case').bound():
        result = soil(layers)
    assert {name: layer.units for name, layer in result.layers.items()} == expected


def test_soil_refuses_unselected_raster_time(tmp_path):
    from trid3nt import case
    from trid3nt.inputs.soil import soil

    expected = {'green_ampt_hydraulic_conductivity': 'cm/h', 'green_ampt_wetting_front_suction': 'cm',
                'green_ampt_porosity': 'cm3/cm3', 'green_ampt_effective_porosity': 'cm3/cm3'}
    layers = {name: _array().assign_attrs(units=unit, quantity=name) for name, unit in expected.items()}
    name = 'green_ampt_hydraulic_conductivity'
    layers[name] = layers[name].expand_dims(time=pd.to_datetime(['2025-01-01', '2025-01-02']))
    with case(tmp_path / 'case').bound(), pytest.raises(Exception, match='select|band|time'):
        soil(layers)


def test_json_path_reaches_pipe_as_a_value(tmp_path):
    path = tmp_path / 'record.json'
    path.write_text('{"depth": 4, "units": "m"}')
    assert pipe_value(path, kind_of(path), tmp_path) == {'depth': 4, 'units': 'm'}


def test_json_path_is_pinned_as_a_value(tmp_path):
    from trid3nt import case
    from trid3nt.workspace.link_lock import Values

    path = tmp_path / 'record.json'
    path.write_text('{"depth": 4, "units": "m"}')
    store = Values(case(tmp_path / 'case').lock, tmp_path)
    assert store.decode(store.encode(path)) == {'depth': 4, 'units': 'm'}


def test_series_reference_time_remains_the_window_origin():
    from trid3nt.inputs.observation import observation

    source = _series().iloc[:3]
    source.attrs['reference_time'] = '2024-12-31T23:00:00Z'
    found = observation(source, to_units='m', to_datum='NAVD88')
    assert found.value == 3
    assert found.series.times_s == (3600.0, 7200.0, 10800.0)


def test_raster_codec_preserves_exact_scientific_attrs(tmp_path):
    from trid3nt import case
    from trid3nt.workspace.link_lock import Values

    original = _array()
    store = Values(case(tmp_path / 'case').lock, tmp_path)
    restored = store.decode(store.encode(original))
    assert set(restored.attrs) == set(original.attrs)
    for key in original.attrs:
        if key == '_FillValue':
            assert np.isnan(restored.attrs[key]) and np.isnan(original.attrs[key])
        else:
            assert restored.attrs[key] == original.attrs[key]


@pytest.mark.usefixtures('inline_runner')
def test_stated_dataarray_replays_from_a_finished_model_version(monkeypatch, tmp_path):
    from trid3nt import case
    from tests.sdk.test_coverage import _DYE, _spotty
    from tests.sdk.test_fill_deck import _planned

    _planned(monkeypatch)
    path = _spotty(tmp_path / 'stated.tif', hole=(slice(0, 0), slice(0, 0)))
    with rioxarray.open_rasterio(path, masked=True) as src:
        original = src.squeeze('band', drop=True).load()
    original.attrs.update(quantity='elevation', units='m', vertical_datum='NAVD88')
    c = case(tmp_path / 'case')
    model = c.model('telemac_dye_release', **_DYE, bed=original)
    result = model.run()
    assert result.run_id
    replay = c.version(model.version).model
    assert isinstance(replay.bed, xr.DataArray)
    np.testing.assert_allclose(replay.bed.values, original.values, equal_nan=True)
    assert set(replay.bed.attrs) == set(original.attrs) and replay.bed.rio.crs == original.rio.crs
    assert replay.bed.attrs['units'] == original.attrs['units']


@pytest.mark.parametrize('kind', ['mesh', 'run'])
def test_real_mesh_and_run_objects_refuse_at_the_pipe_codec(tmp_path, kind):
    from trid3nt.errors import DeclarationError
    from trid3nt.inputs.link_values import write_value
    from trid3nt.inputs.run import FinishedRun
    from trid3nt.mesh.artifact import MeshArtifact

    mesh = MeshArtifact(mesh_id='m', name='mesh', mode='om2d', display_uri='mesh.2dm', crs_authid='EPSG:4326',
                        has_bathymetry=True, node_count=3, element_count=1, bbox=(-122, 45, -121, 46))
    run = FinishedRun(run_id='r', engine='telemac', module=None, record={}, case={}, staged=(), outputs=())
    value = {'mesh': mesh, 'run': run}[kind]
    assert kind_of(value) == kind
    with pytest.raises(DeclarationError, match=kind):
        write_value(value, lambda ext: tmp_path / f'value{ext}')


def _named_weather_and_wave():
    stamps = pd.date_range('2025-01-01T00:00Z', periods=4, freq='h')
    def measured(values, units):
        result = pd.Series(values, index=stamps)
        result.attrs.update(units=units, site_id='station-1', reference_time='2025-01-01T00:00:00Z')
        return result
    return ({'air_temp_c': measured([10, 11, 12, 13], 'degC'),
             'wind_speed_mps': measured([1, 2, 3, 4], 'm/s')},
            {'height': measured([1, 2, 3, 4], 'm'),
             'period': measured([5, 6, 7, 8], 's'),
             'from_direction': measured([30, 60, 90, 120], 'degT')})


def test_named_series_weather_and_wave_select_the_requested_time():
    from trid3nt.inputs.weather import weather
    from trid3nt.inputs.wave import wave

    met, sea = _named_weather_and_wave()
    found = weather(met, at='2025-01-01T01:00:00Z', window_s=3600)
    assert found.site_id == 'station-1'
    assert found.columns['air_temp_c'].values == (11.0, 12.0, 13.0)
    assert found.columns['wind_speed_mps'].units == 'm/s'
    sea_state = wave(sea, at='2025-01-01T01:30:00Z')
    assert (sea_state.height_m, sea_state.peak_period_s, sea_state.from_direction_deg) == (2.0, 6.0, 60.0)
    assert sea_state.site_id == 'station-1' and sea_state.sampled.startswith('2025-01-01T01:00')


def test_named_series_wave_refuses_mismatched_sites_and_times():
    from trid3nt.inputs.wave import wave

    _, sea = _named_weather_and_wave()
    sea['period'].attrs['site_id'] = 'other-station'
    with pytest.raises(Exception, match='site|station'):
        wave(sea, at='2025-01-01T01:30:00Z')
    sea['period'].attrs['site_id'] = 'station-1'
    sea['period'].index = sea['period'].index + pd.Timedelta(minutes=15)
    with pytest.raises(Exception, match='time|instant|sample'):
        wave(sea, at='2025-01-01T01:30:00Z')


def test_named_series_mapping_roundtrips_through_the_case_lock(tmp_path):
    from trid3nt import case
    from trid3nt.workspace.link_lock import Values

    met, _ = _named_weather_and_wave()
    store = Values(case(tmp_path / 'case').lock, tmp_path)
    row = store.encode(met)
    restored = store.decode(row, slot=True)
    assert set(restored) == set(met)
    for name in met:
        pd.testing.assert_series_equal(restored[name], met[name], check_freq=False)
        assert restored[name].attrs == met[name].attrs


def test_cloud_accepts_a_single_timestamped_series():
    from trid3nt.inputs.cloud import cloud

    met, _ = _named_weather_and_wave()
    cover = met['air_temp_c'].copy()
    cover[:] = [1, 2, 3, 4]
    cover.attrs['units'] = 'octa'
    result = cloud(cover, at='2025-01-01T01:00:00Z', window_s=3600)
    assert result.columns['cloud_octas'].values == (2.0, 3.0, 4.0)
    assert result.site_id == 'station-1'


def test_single_series_parquet_file_enters_pipe_as_series(tmp_path):
    value = _series()
    path = tmp_path / 'series.parquet'
    value.to_frame().to_parquet(path)
    assert kind_of(path) == 'series'
    result = pipe_value(path, 'series', tmp_path)
    pd.testing.assert_series_equal(result, value, check_freq=False)
    assert result.attrs == value.attrs


def test_named_series_refuses_partially_missing_station_metadata():
    from trid3nt.inputs.wave import wave

    _, sea = _named_weather_and_wave()
    del sea['period'].attrs['site_id']
    with pytest.raises(Exception, match='site|station'):
        wave(sea, at='2025-01-01T01:30:00Z')


def test_parquet_series_is_accepted_by_rain_and_observation_slots(tmp_path):
    from trid3nt.inputs.observation import observation
    from trid3nt.inputs.rain import rain

    stamps = pd.date_range('2025-01-01T00:00Z', periods=4, freq='h')
    rainfall = pd.Series([1., 2., 3., 4.], index=stamps, name='rain')
    rainfall.attrs['units'] = 'mm'
    rain_path = tmp_path / 'rain.parquet'
    rainfall.to_frame().to_parquet(rain_path)
    result = rain(rain_path, at='2025-01-01T00:00:00Z')
    assert result.series.values == (1., 2., 3., 4.) and result.interval_s == 3600
    level = rainfall.copy()
    level.attrs.update(units='m', vertical_datum='NAVD88')
    level_path = tmp_path / 'level.parquet'
    level.to_frame().to_parquet(level_path)
    measured = observation(level_path, to_units='m', to_datum='NAVD88', at='2025-01-01T01:30:00Z')
    assert measured.value == 2 and measured.sampled.startswith('2025-01-01T01:00')


def test_named_series_refuses_partially_missing_reference_times():
    from trid3nt.inputs.wave import wave

    _, sea = _named_weather_and_wave()
    del sea['period'].attrs['reference_time']
    with pytest.raises(Exception, match='reference|time'):
        wave(sea, at='2025-01-01T01:30:00Z')
