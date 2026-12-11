"""SYNTHETIC OFFLINE checks for explicit vertical datum moves."""

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from trid3nt import case, find
from trid3nt.routines import OpsError


def _source(tmp_path, *, datum='CRD', offset=1.5):
    path = tmp_path / 'source.tif'
    with rasterio.open(path, 'w', driver='GTiff', width=2, height=2, count=1, dtype='float32',
                       crs='EPSG:32610', transform=from_origin(500000, 5000020, 10, 10)) as dst:
        dst.write(np.full((2, 2), 3.0, dtype='float32'), 1)
    return {'uri': str(path), 'name': 'survey', 'layer_type': 'raster', 'quantity': 'bed_elevation_m', 'units': 'm',
            'vertical_datum': datum, 'datum_offset_m': offset, 'datum_offset_frame': 'NAVD88'}


def test_published_offset_is_a_visible_move_and_carries_provenance(tmp_path):
    from trid3nt.routines.to_datum import to_datum

    c = case(tmp_path / 'case')
    with c.bound():
        result = to_datum(_source(tmp_path), 'NAVD88')
        with rasterio.open(c.path(result.uri)) as src:
            assert np.allclose(src.read(1), 4.5)
    assert result.vertical_datum == 'NAVD88'
    assert result.quantity == 'bed_elevation_m'
    assert any('survey' in note and '1.500' in note for note in result.notes)
    assert find('terrain').fetch('usgs.three_dep.one_3_arcsec').pipe(to_datum, 'NAVD88').args['target'] == 'NAVD88'


def test_pipe_refuses_positional_arguments_without_named_parameters():
    from trid3nt.errors import DeclarationError

    def unnamed(value, *args):
        return value

    with pytest.raises(DeclarationError) as refused:
        find('terrain').fetch('usgs.three_dep.one_3_arcsec').pipe(unnamed, 'anything')
    assert refused.value.error_code == 'CHAIN_ARGUMENTS'


def test_missing_offset_refuses_by_name(tmp_path):
    from trid3nt.routines.to_datum import to_datum

    with pytest.raises(OpsError) as refused:
        to_datum(_source(tmp_path, offset=None), 'NAVD88')
    assert 'DATUM' in refused.value.error_code
    assert 'CRD' in str(refused.value)


def test_a_source_publishing_no_shift_is_moved_by_the_offset_measured_at_its_own_point(tmp_path, monkeypatch):
    from trid3nt.inputs import datum_offset
    from trid3nt.inputs.vertical_datum import Offset
    from trid3nt.routines.to_datum import to_datum

    seen = []
    monkeypatch.setattr(datum_offset, 'datum_offset', lambda point, a, b: seen.append((list(point), a, b))
                        or Offset(0.25, 'egm2008', 'navd88', 'NOAA VDatum', None, tuple(point)))
    c = case(tmp_path / 'case')
    with c.bound():
        result = to_datum(_source(tmp_path, datum='EGM2008', offset=None), 'NAVD88', at=[-123.0, 45.0])
        with rasterio.open(c.path(result.uri)) as src:
            assert np.allclose(src.read(1), 3.25)
    # Asked at the point of the layer's own footprint nearest the stated one, never at the stated point itself.
    assert [(a, b) for _p, a, b in seen] == [('egm2008', 'navd88')] and seen[0][0][0] == pytest.approx(-123.0, abs=1e-3)
    assert any('NOAA VDatum' in note for note in result.notes) and result.vertical_datum == 'NAVD88'


def test_a_measured_pair_nothing_publishes_refuses_by_name(tmp_path, monkeypatch):
    from trid3nt.inputs import datum_offset
    from trid3nt.inputs.vertical_datum import DatumError
    from trid3nt.routines.to_datum import to_datum

    def none(*args):
        raise DatumError('DATUM_OFFSET_NOT_PUBLISHED', 'no grid reaches the point')

    monkeypatch.setattr(datum_offset, 'datum_offset', none)
    with pytest.raises(OpsError) as refused:
        to_datum(_source(tmp_path, datum='EGM2008', offset=None), 'NAVD88', at=[-123.0, 45.0])
    assert refused.value.error_code == 'DATUM_OFFSET_NOT_PUBLISHED'


@pytest.mark.parametrize(('field', 'code'), [('quantity', 'TO_DATUM_QUANTITY_REQUIRED'),
                                            ('units', 'TO_DATUM_UNITS_REQUIRED')])
def test_move_requires_the_source_quantity_and_units(tmp_path, field, code):
    from trid3nt.routines.to_datum import to_datum

    source = _source(tmp_path)
    del source[field]
    with pytest.raises(OpsError) as refused:
        to_datum(source, 'NAVD88')
    assert refused.value.error_code == code


def test_merge_datum_refusal_offers_to_datum(tmp_path):
    from trid3nt.routines.merge_surfaces import merge_surfaces

    first = _source(tmp_path)
    second = {**first, 'name': 'terrain', 'vertical_datum': 'NAVD88', 'datum_offset_m': None}
    with case(tmp_path / 'case').bound(), pytest.raises(OpsError) as refused:
        merge_surfaces([first, second])
    assert 'to_datum' in str(refused.value)
    assert refused.value.remedies == ('to_datum',)


def test_merge_refuses_hidden_offset_arguments(tmp_path):
    from trid3nt.routines.merge_surfaces import merge_surfaces

    with pytest.raises(OpsError, match='to_datum'):
        merge_surfaces([_source(tmp_path)], offsets=[1.5])


def test_move_refuses_an_offset_without_provenance(tmp_path):
    from trid3nt.routines.to_datum import to_datum

    with pytest.raises(OpsError) as refused:
        to_datum(_source(tmp_path, offset=None), 'NAVD88', offset=1.5)
    assert refused.value.error_code == 'TO_DATUM_OFFSET_INVALID'


def test_move_refuses_an_ambiguous_quantity(tmp_path):
    from trid3nt.routines.to_datum import to_datum

    with pytest.raises(OpsError) as refused:
        to_datum({**_source(tmp_path), 'quantity': 'bathymetry'}, 'NAVD88')
    assert refused.value.error_code == 'TO_DATUM_QUANTITY_REQUIRED'


def test_bed_does_not_apply_a_published_shift_implicitly(tmp_path):
    from trid3nt.inputs.bed import bed
    from trid3nt.inputs.user_input import UserInputError

    with pytest.raises(UserInputError, match='to_datum'):
        bed(_source(tmp_path), frame='NAVD88')


def test_depth_move_preserves_quantity_and_uses_the_correct_sign(tmp_path):
    from trid3nt.routines.to_datum import to_datum

    source = {**_source(tmp_path), 'quantity': 'depth_below_datum_m'}
    c = case(tmp_path / 'case')
    with c.bound():
        result = to_datum(source, 'NAVD88')
        with rasterio.open(c.path(result.uri)) as src:
            assert np.allclose(src.read(1), 1.5)
    assert result.quantity == source['quantity']


def test_supplied_official_offset_is_recorded(tmp_path):
    from trid3nt.routines.to_datum import to_datum

    offset = {'offset_m': 0.25, 'from_frame': 'egm2008', 'to_frame': 'navd88',
              'source': 'NOAA VDatum', 'lon': -123.0, 'lat': 45.0}
    source = _source(tmp_path, datum='EGM2008', offset=None)
    c = case(tmp_path / 'case')
    with c.bound():
        result = to_datum(source, 'NAVD88', offset=offset)
        with rasterio.open(c.path(result.uri)) as src:
            assert np.allclose(src.read(1), 3.25)
    assert any('NOAA VDatum' in note for note in result.notes)


def test_chain_run_frame_and_replay_preserve_the_offset(monkeypatch, tmp_path):
    import asyncio
    from trid3nt.inputs.input import Input
    from trid3nt.inputs.slots import BED
    from trid3nt.runtime import fill
    from trid3nt.runtime.chains import Chains
    from trid3nt.routines.to_datum import to_datum

    c = case(tmp_path / 'case')
    scratch = c.root / 'cache' / 'datum-check'
    scratch.mkdir(parents=True)
    source = _source(tmp_path)
    root = find('terrain').fetch('usgs.three_dep.one_3_arcsec').pipe(to_datum, 'run')
    row = Input(BED, name='bed').find('terrain')
    env = fill._Env(run={'vertical_frame': 'NAVD88'}, data={})
    async def context(*args):
        return {}
    async def request(env, head, pinned, options, old, **kwargs):
        return {'source': pinned, 'request': {}, 'source_version': 'test', 'rank': 1, 'count': 1}
    async def fetch(*args):
        return source
    monkeypatch.setattr(fill, '_chain_context', context)
    monkeypatch.setattr(fill, '_chain_request', request)
    monkeypatch.setattr(fill, '_chain_fetch', fetch)
    monkeypatch.setattr(fill, '_chain_feedback', lambda *args: None)
    with c.bound():
        graph = Chains(c.lock, 'model', {'bed': root}, {}, scratch)
        result = asyncio.run(graph.resolve(env, row, root))
        record = graph.record()
        with graph.values.publish(graph.rows, {}):
            c.lock.data['chains'] = {'version': 1, 'models': {'model': record}}
            c.lock.save()
        again_scratch = c.root / 'cache' / 'datum-replay'
        again_scratch.mkdir()
        replay = Chains(c.lock, 'model', {'bed': root}, {}, again_scratch)
        async def no_fetch(*args):
            raise AssertionError('pinned source fetched again')
        monkeypatch.setattr(fill, '_chain_fetch', no_fetch)
        again = asyncio.run(replay.resolve(env, row, root))
    assert result.vertical_datum == again.vertical_datum == 'NAVD88'
    assert result.notes == again.notes


def test_a_measured_offset_is_applied_and_a_replay_reuses_the_kept_result_without_measuring_again(monkeypatch, tmp_path):
    import asyncio
    from trid3nt.inputs import vertical_datum
    from trid3nt.inputs.input import Input
    from trid3nt.inputs.slots import BED
    from trid3nt.runtime import fill
    from trid3nt.runtime.chains import Chains
    from trid3nt.routines.to_datum import to_datum
    from trid3nt.inputs import datum_offset

    seen = []
    def measure(point, from_frame, to_frame):
        seen.append((list(point), from_frame, to_frame))
        return vertical_datum.Offset(0.25, 'egm2008', 'navd88', 'NOAA VDatum', None, (-123.0, 45.0))
    monkeypatch.setattr(vertical_datum, '_point_of', lambda source, at: tuple(at))
    monkeypatch.setattr(datum_offset, 'datum_offset', measure)
    source = _source(tmp_path, datum='EGM2008', offset=None)
    c = case(tmp_path / 'case')
    root = find('terrain').fetch('usgs.three_dep.one_3_arcsec').pipe(to_datum, 'NAVD88', at=[-123.0, 45.0])
    row = Input(BED, name='bed').find('terrain')
    env = fill._Env(run={'vertical_frame': 'NAVD88'}, data={})
    async def context(*args): return {}
    async def request(env, head, pinned, options, old, **kwargs):
        return {'source': pinned, 'request': {}, 'source_version': 'test', 'rank': 1, 'count': 1}
    async def source_fetch(*args): return source
    monkeypatch.setattr(fill, '_chain_context', context)
    monkeypatch.setattr(fill, '_chain_request', request)
    monkeypatch.setattr(fill, '_chain_fetch', source_fetch)
    monkeypatch.setattr(fill, '_chain_feedback', lambda *args: None)
    scratch = c.root / 'cache' / 'official'; scratch.mkdir(parents=True)
    with c.bound():
        graph = Chains(c.lock, 'model', {'bed': root}, {}, scratch)
        first = asyncio.run(graph.resolve(env, row, root))
        record = graph.record()
        with graph.values.publish(graph.rows, {}):
            c.lock.data['chains'] = {'version': 1, 'models': {'model': record}}
            c.lock.save()
    monkeypatch.setattr(datum_offset, 'datum_offset', lambda *args: pytest.fail('a kept result measured again'))
    scratch2 = c.root / 'cache' / 'official-replay'; scratch2.mkdir()
    with c.bound():
        graph = Chains(c.lock, 'model', {'bed': root}, {}, scratch2)
        second = asyncio.run(graph.resolve(env, row, root))
    assert first.notes == second.notes
    assert seen == [([-123.0, 45.0], 'egm2008', 'navd88')]
    assert any('NOAA VDatum' in note for note in first.notes)
