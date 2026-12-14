import asyncio
from pathlib import Path
import pytest
from trid3nt import case, find
from trid3nt.inputs import layered_conductivity, Transmissivity, DepthBelowSurface
from trid3nt.runtime import fill
from trid3nt.runtime.chains import Chains
from trid3nt.inputs.input import Input
from trid3nt.inputs.slots import CONDUCTIVITY
from trid3nt_contracts.execution import LayerURI


@pytest.mark.parametrize(('source', 'quantity'), [
    ('usgs.des_moines_mf6.k', 'aquifer_hydraulic_conductivity'),
    ('usgs.des_moines_mf6.layers', 'aquifer_layer_elevation'),
])
def test_des_moines_frame_source_can_be_pinned(monkeypatch, source, quantity):
    from trid3nt.runtime.match import Need

    async def need(env, decl, data_class, label, **kwargs):
        return Need(label, data_class, lon=-93.65, lat=41.67, of=quantity)

    async def ask(env, choice, decl, **kwargs):
        return {'bbox': [-93.67, 41.66, -93.64, 41.69]}

    monkeypatch.setattr(fill, '_need', need)
    monkeypatch.setattr(fill, '_ask_for', ask)
    row = Input(CONDUCTIVITY, name='conductivity').find('aquifer property', of=quantity)
    selected = asyncio.run(fill._chain_request(None, row, source, {}, {}, unchanged=False))
    assert selected['source'] == source
    assert selected['request']['bbox'] == [-93.67, 41.66, -93.64, 41.69]
    assert len(selected['source_version']) == 64
    replay = asyncio.run(fill._chain_request(None, row, source, {}, selected, unchanged=True))
    assert replay == selected


def test_pair_and_form(monkeypatch, tmp_path):
    from trid3nt.runtime.match import Need

    c=case(tmp_path/'case')
    scratch=c.root/'cache'/'pair-probe'
    scratch.mkdir(parents=True)
    a=find('aquifer property',of='aquifer_hydraulic_conductivity').fetch('usgs.des_moines_mf6.k')
    b=find('aquifer property',of='aquifer_layer_elevation').fetch('usgs.des_moines_mf6.layers')
    root=layered_conductivity(a,b)
    row=Input(CONDUCTIVITY,name='conductivity').find('aquifer property',of='aquifer_hydraulic_conductivity')
    async def context(*a): return {}
    async def need(env, head, data_class, label, **kwargs):
        return Need(label, data_class, lon=-93.65, lat=41.67, of=head.observes)
    async def ask(env, choice, head, **kwargs):
        return {'bbox': [-93.67, 41.66, -93.64, 41.69]}
    async def fetch(env, head, source, request):
        return [LayerURI(layer_id=source,name=source,layer_type='raster',uri='s3://cache/'+source+'.tif',model_layer=1)]
    monkeypatch.setattr(fill,'_chain_context',context)
    monkeypatch.setattr(fill,'_need',need)
    monkeypatch.setattr(fill,'_ask_for',ask)
    monkeypatch.setattr(fill,'_chain_fetch',fetch)
    monkeypatch.setattr(fill,'_chain_feedback',lambda *a:None)
    with c.bound():
        from trid3nt.store import objects
        for name in ('usgs.des_moines_mf6.k','usgs.des_moines_mf6.layers'):
            objects.client().put_object(Bucket='cache',Key=name+'.tif',Body=b'synthetic raster bytes')
        graph=Chains(c.lock,'model',{'conductivity':root},{},scratch)
        result=asyncio.run(graph.resolve(None,row,root))
        record=graph.record()
        with graph.values.publish(graph.rows, {}):
            c.lock.data["chains"]={"version":1,"models":{"model":record}}
            c.lock.save()
        replay_scratch=c.root/'cache'/'pair-replay'
        replay_scratch.mkdir()
        replay=Chains(c.lock,'model',{'conductivity':root},{},replay_scratch)
        async def no_fetch(*args, **kwargs):
            raise AssertionError('a pinned pair fetched again')
        monkeypatch.setattr(fill,'_chain_fetch',no_fetch)
        again=asyncio.run(replay.resolve(None,row,root))
        assert again['layers'][0].model_layer == result['layers'][0].model_layer
        assert again['surfaces'][0].model_layer == result['surfaces'][0].model_layer
    assert result['layers'][0].model_layer == 1
    assert result['surfaces'][0].model_layer == 1
    assert result['layers'][0].uri != 's3://cache/usgs.des_moines_mf6.k.tif'


def test_alternative_form_becomes_one_link(tmp_path):
    m=case(tmp_path/'case').model('modflow_water_table')
    m.conductivity=Transmissivity(find('aquifer property',of='aquifer_transmissivity').fetch('usgs.conus_surficial_groundwater.transmissivity'))
    m.water_table=DepthBelowSurface(find('groundwater level',of='water_table_depth').fetch('usgs.conus_surficial_groundwater.water_table_depth'))
    assert m._chains['conductivity'].form is Transmissivity
    assert m._chains['water_table'].form is DepthBelowSurface


def test_typed_find_resolves_in_the_case_graph(monkeypatch, tmp_path):
    m=case(tmp_path/'case').model('modflow_water_table')
    m.conductivity=Transmissivity(find('aquifer property',of='aquifer_transmissivity').fetch('usgs.conus_surficial_groundwater.transmissivity'))
    root=m._chains['conductivity']
    scratch=m._case.root/'cache'/'form-probe'; scratch.mkdir(parents=True)
    async def context(*a): return {}
    async def request(env, head, pinned, options, old, **kwargs):
        return {'source':pinned,'request':{},'source_version':'test','rank':1,'count':1}
    async def fetch(env, head, source, request): return 140.0
    monkeypatch.setattr(fill,'_chain_context',context)
    monkeypatch.setattr(fill,'_chain_request',request)
    monkeypatch.setattr(fill,'_chain_fetch',fetch)
    monkeypatch.setattr(fill,'_chain_feedback',lambda *a:None)
    with m._case.bound():
        graph=Chains(m._case.lock,'model',{'conductivity':root},{},scratch)
        resolved=asyncio.run(graph.resolve(None,m._workflow.input('conductivity'),root))
    assert isinstance(resolved,Transmissivity) and resolved.value==140.0


def test_typed_values_survive_model_configuration_roundtrip(tmp_path):
    c = case(tmp_path / 'case')
    original = c.model('modflow_water_table', thickness=28.0,
                       conductivity=Transmissivity(140.0), water_table=DepthBelowSurface(2.0))
    configuration = original._configuration()
    replay = c.model('modflow_water_table', **configuration['inputs'])
    replay._restore_configuration(configuration)
    assert replay.version == original.version
    assert replay.conductivity == Transmissivity(140.0)
    assert replay.water_table == DepthBelowSurface(2.0)


def test_missing_canonical_source_leaves_a_typed_fixit(monkeypatch, tmp_path):
    from trid3nt.runtime.fill import Fill, REJECTED, Verdict
    from trid3nt.workspace.model import Model

    async def filling(self, warning, rows=None):
        state = Fill(self._workflow)
        state.inputs['water_table'] = Verdict(REJECTED, code='DATA_NEED_UNMATCHED', reason='No elevation source.')
        return state, None, None

    monkeypatch.setattr(Model, '_filling', filling)
    model = case(tmp_path / 'case').model('modflow_water_table')
    assert not model.run(plan=True).form.ready
    script = (tmp_path / 'case' / 'case.py').read_text()
    assert any(line.strip().startswith('m.water_table') and line.rstrip().endswith('= ...')
               for line in script.splitlines())
    refused = model.run(plan=True)
    assert refused.code == 'CASE_VALUE_REQUIRED'
    assert 'DepthBelowSurface' in refused.sentence


def test_missing_fixit_refreshes_choice_revisions_before_refusal(monkeypatch, tmp_path):
    from trid3nt.assist.codegen import pin_missing_aquifer, resolve_gaps
    from trid3nt.errors import DeclarationError
    from trid3nt.inputs import review
    from trid3nt.runtime.fill import Fill, REJECTED, Verdict

    monkeypatch.setattr(review, 'has_asker', lambda: False)
    model = case(tmp_path / 'case').model('modflow_water_table')
    state = Fill(model._workflow)
    state.inputs['water_table'] = Verdict(REJECTED, code='DATA_NEED_UNMATCHED', reason='No elevation source.')
    pin_missing_aquifer(model, state)
    path = model._case.root / 'case.py'
    written = path.read_bytes()
    with pytest.raises(DeclarationError) as refused:
        asyncio.run(resolve_gaps(model))
    assert refused.value.error_code == 'CASE_VALUE_REQUIRED'
    assert path.read_bytes() == written


def test_missing_fixit_does_not_rebase_over_a_person_edit(tmp_path):
    from trid3nt.assist.codegen import pin_missing_aquifer
    from trid3nt.errors import DeclarationError
    from trid3nt.runtime.fill import Fill, REJECTED, Verdict

    model = case(tmp_path / 'case').model('modflow_water_table')
    state = Fill(model._workflow)
    state.inputs['water_table'] = Verdict(REJECTED, code='DATA_NEED_UNMATCHED', reason='No elevation source.')
    pin_missing_aquifer(model, state)
    path = model._case.root / 'case.py'
    edited = path.read_bytes() + b'\n# person edit\n'
    path.write_bytes(edited)
    with pytest.raises(DeclarationError) as refused:
        pin_missing_aquifer(model, state)
    assert refused.value.error_code == 'CASE_SCRIPT_CHANGED'
    assert path.read_bytes() == edited


def test_missing_source_preserves_an_explicit_alternative_link(monkeypatch, tmp_path):
    from trid3nt.runtime.fill import Fill, REJECTED, Verdict
    from trid3nt.workspace.model import Model

    async def filling(self, warning, rows=None):
        state = Fill(self._workflow)
        state.inputs['water_table'] = Verdict(REJECTED, code='DATA_NEED_UNMATCHED', reason='No elevation source.')
        return state, None, None

    monkeypatch.setattr(Model, '_filling', filling)
    model = case(tmp_path / 'case').model('modflow_water_table')
    model.conductivity = Transmissivity(find('aquifer property', of='aquifer_transmissivity').fetch('usgs.conus_surficial_groundwater.transmissivity'))
    model.run(plan=True)
    script = (tmp_path / 'case' / 'case.py').read_text()
    assert 'Transmissivity(' in script
    assert 'usgs.conus_surficial_groundwater.transmissivity' in script


def test_layered_input_pins_each_stated_file(tmp_path):
    layers = tmp_path / 'layers.tif'
    surface = tmp_path / 'surface.tif'
    layers.write_bytes(b'synthetic conductivity raster')
    surface.write_bytes(b'synthetic elevation raster')
    model = case(tmp_path / 'case').model('modflow_water_table')
    model.conductivity = layered_conductivity([str(layers)], [str(surface)])
    model._pin_inputs()
    assert model.conductivity['layers'][0].startswith('s3://data/')
    assert model.conductivity['surfaces'][0].startswith('s3://data/')
    assert set(model._taken) >= {'conductivity.layers.0', 'conductivity.surfaces.0'}


def test_a_failed_source_is_not_rewritten_as_a_missing_value(monkeypatch, tmp_path):
    from trid3nt.runtime.fill import Fill, REJECTED, Verdict
    from trid3nt.workspace.model import Model

    async def filling(self, warning, rows=None):
        state = Fill(self._workflow)
        state.inputs['water_table'] = Verdict(REJECTED, code='SOURCE_FAILED', reason='The source failed.')
        return state, None, None

    monkeypatch.setattr(Model, '_filling', filling)
    model = case(tmp_path / 'case').model('modflow_water_table')
    result = model.run(plan=True)
    assert result.code == 'SOURCE_FAILED'
    assert not (tmp_path / 'case' / 'case.py').exists()
