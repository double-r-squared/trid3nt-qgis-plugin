"""SYNTHETIC OFFLINE: segment controls and stop records."""

import inspect

import pytest

from trid3nt.entries import CATALOGS
from trid3nt.inputs.run import _finished
from trid3nt.runtime import journal
from trid3nt.runtime.fill import Fill
from trid3nt.solver.stop import SolveStopped
from trid3nt.workspace.model import Model
from trid3nt.workspace.runs import Runs


def test_model_run_exposes_segment_controls():
    params = inspect.signature(Model.run).parameters
    assert {'until_step', 'until_time', 'time_limit'} <= set(params)
    assert 'check_steps' not in params


def test_only_a_segment_at_its_model_end_is_finished():
    assert _finished({'stop': {'reason': 'end', 'at_step': 20, 'at_time': 20.0}})
    for reason in ('until_step', 'until_time', 'cancel', 'time_limit', 'ephemeral_lapsed'):
        assert not _finished({'stop': {'reason': reason, 'at_step': 10, 'at_time': 10.0}})


def test_stopped_segment_does_not_become_a_study_finished_run(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from trid3nt import case
    from trid3nt.mesh import step as mesh_step
    from trid3nt.workspace import model as model_module, version as version_module
    from trid3nt.workspace.lock import Lock

    c = case(tmp_path / 'case')
    c.root.joinpath('versions').mkdir(exist_ok=True)
    with Lock.edited(c.root) as lock:
        lock.data['models']['model'] = {'deck': {'sha256': 'd', 'files': {}}}
    artifact = SimpleNamespace(to_json=lambda: {}, bbox=None)
    deck = SimpleNamespace(state=SimpleNamespace(env=SimpleNamespace(run={'mesh': {'artifact': artifact}})),
                           staged={'inputs': [{'gs_uri': 's3://runs/r/file', 'dest': 'file'}]})
    calls = []
    monkeypatch.setattr(model_module, '_images', lambda *_: {})
    monkeypatch.setattr(mesh_step, 'mesh_record', lambda _: {})
    monkeypatch.setattr(version_module, 'hold_finished', lambda *args: calls.append(args) or {})
    record = {'run_id': 'r', 'engine': 'telemac', 'stop': {'reason': 'until_step'}}
    model_module._ran(c, 'model', 'a' * 64, record, deck)
    assert calls == [] and 'finished' not in c.lock.data['models']['model']


def test_journal_carries_the_reason_and_instant():
    stop = {'reason': 'until_step', 'at_step': 5, 'at_time': 10.0}
    record = journal.build_record(run_id='R', engine='telemac', module='telemac2d', inputs={}, result=None,
                                  wall_seconds=1.0, origin='test', notes=[], stop=stop)
    assert record['stop'] == stop
    assert 'check_steps' not in record and 'stopped' not in record


def test_geoclaw_refuses_a_step_limit_by_name():
    workflow = CATALOGS['template']['geoclaw_tsunami_inundation'].fn.workflow
    refused = workflow.judged(Fill(workflow=workflow, carried={'until_step': 5}))
    assert 'until_step' in refused and 'until_step' in refused['until_step'].reason


@pytest.mark.parametrize('template', ['artemis_harbor_agitation', 'tomawac_nearshore_waves'])
def test_non_duration_telemac_modules_keep_normal_runs_and_refuse_segments(template):
    wf = CATALOGS['template'][template].fn.workflow
    run = {}
    assert wf._segment(run, {}, {}) == {}
    refused = wf.judged(Fill(workflow=wf, carried={'until_step': 5}))
    assert 'until_step' in refused and 'until_step' in refused['until_step'].reason


@pytest.mark.parametrize('reason, word', [('SCRIPT_TIME_BUDGET', 'time'), ('USER_STOP', 'user'),
                                           ('ephemeral_lapsed', 'lapsed')])
def test_stop_sentence_reports_the_actual_reason(reason, word):
    assert word in SolveStopped('RUN', 'step 5', reason=reason).sentence().lower()


def test_stop_record_keeps_the_actual_solver_step_and_time():
    stopped = SolveStopped('RUN', 'step 5 of 20, t = 12.5 s of 100 s', reason='SCRIPT_TIME_BUDGET')
    assert stopped.record() == {'reason': 'time_limit', 'at_step': 5, 'at_time': 12.5}


def test_case_runs_exposes_indexed_state_handle():
    assert hasattr(Runs, '__getitem__')


def test_continuation_state_roundtrips_through_portable_reviewed_deck():
    from trid3nt.workspace.deck_state import decode, encode
    from trid3nt.workspace.runs import State

    state = State('telemac', 's3://runs/r/restart_domain.slf', 300.0, 'r')
    encoded = encode({'initial_state': state}, None, lambda path: str(path))
    assert decode(encoded, None, lambda path: path)['initial_state'] == state


def test_case_run_state_is_available_only_for_safe_stop_reasons(monkeypatch, tmp_path):
    from trid3nt.store import journal as store_journal
    from trid3nt.store.objects import FileStore

    rows = [{'run_id': 'a', 'engine': 'telemac', 'stop': {'reason': 'until_step'},
             'state': {'uri': 's3://runs/a/restart_domain.slf', 'at_time': 100.0}},
            {'run_id': 'b', 'engine': 'telemac', 'stop': {'reason': 'time_limit'},
             'state': {'uri': 's3://runs/b/restart_domain.slf', 'at_time': 150.0}}]
    monkeypatch.setattr(store_journal, 'read_records', lambda *_: rows)
    FileStore(tmp_path).put_object(Bucket='runs', Key='a/restart_domain.slf', Body=b'state')
    assert Runs(tmp_path)[-2].state().at_time == 100.0
    with pytest.raises(Exception, match='time_limit'):
        Runs(tmp_path)[-1].state()


def test_state_refuses_when_the_recorded_file_is_missing(monkeypatch, tmp_path):
    from trid3nt.store import journal as store_journal

    monkeypatch.setattr(store_journal, 'read_records', lambda *_: [
        {'run_id': 'a', 'engine': 'telemac', 'stop': {'reason': 'end'},
         'state': {'uri': 's3://runs/a/restart_domain.slf', 'at_time': 100.0}}])
    with pytest.raises(Exception, match='state|held|gone'):
        Runs(tmp_path)[-1].state()


def test_named_run_handle_refuses_an_unknown_run(monkeypatch, tmp_path):
    from trid3nt.store import journal as store_journal

    monkeypatch.setattr(store_journal, 'read_records', lambda *_: [])
    with pytest.raises(Exception) as error:
        Runs(tmp_path)['missing']
    assert error.value.error_code == 'RUN_UNKNOWN'


def test_segment_time_accepts_duration_text_and_rejects_invalid_values():
    from trid3nt.runtime.segment import seconds

    assert seconds('6h', 'until_time') == 21600.0
    assert seconds(120, 'time_limit') == 120.0
    for value in (True, 0, -1, 'yesterday'):
        with pytest.raises(Exception, match='until_time'):
            seconds(value, 'until_time')


def test_workflow_validates_and_accepts_textual_until_time():
    wf = CATALOGS['template']['geoclaw_tsunami_inundation'].fn.workflow
    assert 'until_time' not in wf.judged(Fill(workflow=wf, carried={'until_time': '6h'}))
    assert 'until_time' in wf.judged(Fill(workflow=wf, carried={'until_time': -1}))
    deck, _ = wf._segment({}, {'until_time': '10min'}, wf.steering)
    assert deck['CLAW_TFINAL'] == 600.0


def test_workflow_refuses_a_state_that_did_not_come_from_a_run():
    wf = CATALOGS['template']['telemac_dye_release'].fn.workflow
    refused = wf.judged(Fill(workflow=wf, carried={'initial_state': {'uri': 'somewhere'}}))
    assert 'initial_state' in refused and 'state' in refused['initial_state'].reason.lower()


def test_telemac_segment_uses_the_absolute_continuation_clock():
    workflow = CATALOGS['template']['telemac_dye_release'].fn.workflow
    from trid3nt.engines.telemac.workflow import _SETTLED

    run = {_SETTLED: {'server_facts': {'duration_s': 3600.0},
                      'keywords': {'TIME_STEP': 2.0, 'DURATION': 3600.0}, 'start_time_s': 1000.0}}
    keywords = workflow._segment(run, {}, {'until_time': 1400.0, 'until_step': 300})
    assert keywords['DURATION'] == 400.0
    assert run['stop']['reason'] == 'until_time'


def test_telemac_fixed_steps_do_not_end_before_the_requested_time():
    import math
    from trid3nt.engines.telemac.workflow import _SETTLED

    workflow = CATALOGS['template']['telemac_dye_release'].fn.workflow
    run = {_SETTLED: {'server_facts': {'duration_s': 3600.0},
                      'keywords': {'TIME_STEP': 2.0, 'DURATION': 3600.0}, 'start_time_s': 1000.0}}
    deck = workflow._segment(run, {}, {'until_time': 1400.2})
    # The dictionary allows the duration-derived step count to be rounded to nearest.
    steps = max(math.floor(deck['DURATION'] / 2.0 + 0.5), deck['NUMBER_OF_TIME_STEPS'])
    assert 1000.0 + steps * 2.0 == 1402.0


def test_telemac_continuation_reads_the_double_precision_state_format():
    from trid3nt.engines.telemac.workflow import _SETTLED
    from trid3nt.workspace.runs import State

    workflow = CATALOGS['template']['telemac_dye_release'].fn.workflow
    run = {_SETTLED: {'server_facts': {'duration_s': 3600.0},
                      'keywords': {'TIME_STEP': 2.0, 'DURATION': 3600.0}, 'start_time_s': 1000.0}}
    state = State('telemac', 's3://runs/r/restart_domain.slf', 1000.0)
    deck = workflow._segment(run, {}, {'initial_state': state, 'until_time': 1400.0})
    assert deck['PREVIOUS_COMPUTATION_FILE_FORMAT'] == 'SERAFIND'


def test_telemac_continuation_refuses_resetting_the_absolute_clock():
    from trid3nt.engines.telemac.workflow import _SETTLED
    from trid3nt.workspace.runs import State

    workflow = CATALOGS['template']['telemac_dye_release'].fn.workflow
    run = {_SETTLED: {'server_facts': {'duration_s': 3600.0},
                      'keywords': {'TIME_STEP': 2.0, 'DURATION': 3600.0}, 'start_time_s': 1000.0}}
    state = State('telemac', 's3://runs/r/restart_domain.slf', 1000.0)
    with pytest.raises(Exception, match='INITIAL TIME SET TO ZERO|absolute'):
        workflow._segment(run, {'INITIAL TIME SET TO ZERO': True}, {'initial_state': state})


def test_telemac_continuation_refuses_a_different_restart_record():
    from trid3nt.engines.telemac.workflow import _SETTLED
    from trid3nt.workspace.runs import State

    workflow = CATALOGS['template']['telemac_dye_release'].fn.workflow
    run = {_SETTLED: {'server_facts': {'duration_s': 3600.0},
                      'keywords': {'TIME_STEP': 2.0, 'DURATION': 3600.0}, 'start_time_s': 1000.0}}
    state = State('telemac', 's3://runs/r/restart_domain.slf', 1000.0)
    with pytest.raises(Exception, match='RECORD NUMBER FOR RESTART|last'):
        workflow._segment(run, {'RECORD NUMBER FOR RESTART': 1}, {'initial_state': state})


def test_geoclaw_time_stop_forces_a_checkpoint_at_the_selected_time():
    workflow = CATALOGS['template']['geoclaw_tsunami_inundation'].fn.workflow
    keywords, stop = workflow._segment({}, {'until_time': 600.0}, workflow.steering)
    assert keywords['CLAW_TFINAL'] == 600.0
    assert keywords['CLAW_CHECKPT_STYLE'] == 2
    assert keywords['CLAW_CHECKPT_TIMES'] == [600.0]
    assert stop['reason'] == 'until_time'


def test_telemac_continuation_uses_only_initial_state():
    workflow = CATALOGS['template']['telemac_dye_release'].fn.workflow
    refused = workflow.judged(Fill(workflow=workflow, inputs={
        'PREVIOUS_COMPUTATION_FILE': __import__('trid3nt.runtime.fill', fromlist=['Verdict']).Verdict(
            'accepted', 's3://runs/r/restart_domain.slf')}))
    assert 'initial_state' in str(refused).lower()


def test_journal_records_the_saved_state():
    state = {'uri': 's3://runs/r/restart_domain.slf', 'at_time': 20.0}
    record = journal.build_record(run_id='R', engine='telemac', module='telemac2d', inputs={}, result=None,
                                  wall_seconds=1.0, origin='test', notes=[], state=state)
    assert record['state'] == state


def test_telemac_state_uses_the_saved_record_time(monkeypatch):
    from trid3nt.engines.telemac.authoring import initial_state
    from trid3nt.engines.telemac.modules import outputs
    from trid3nt.solver import solver

    monkeypatch.setattr(solver, '_download_object', lambda uri, path: None)
    monkeypatch.setattr(outputs, 'read_selafin', lambda path: {'times': [250.0, 400.0]})
    assert initial_state.saved_time('s3://runs/r/restart_domain.slf') == 400.0


def test_geoclaw_continuation_takes_the_framework_state(monkeypatch):
    from types import SimpleNamespace
    from trid3nt.engines.geoclaw import workflow as geoclaw
    from trid3nt.workspace.runs import State

    wf = CATALOGS['template']['geoclaw_tsunami_inundation'].fn.workflow
    monkeypatch.setattr(geoclaw, 'previous_run', lambda uri: SimpleNamespace(uri=uri, name='fort.chk00001'))
    keywords = {}
    previous = wf._restarted(keywords, wf.steering, State('geoclaw', 's3://runs/r/fort.chk00001', 300.0))
    assert previous.uri.endswith('fort.chk00001')
    assert keywords['CLAW_RESTART'] is True and keywords['CLAW_RESTART_FILE'] == 'fort.chk00001'
    with pytest.raises(Exception, match='initial_state'):
        wf._restarted({'CLAW_RESTART_FILE': 's3://runs/r/fort.chk00001'}, wf.steering)


def test_codegen_writes_segment_controls_and_state_reference(tmp_path):
    from trid3nt import case
    from trid3nt.assist.codegen import _render
    from trid3nt.workspace.model import Form
    from trid3nt.workspace.runs import State

    model = case(tmp_path / 'case').model('telemac_dye_release')
    state = State('telemac', 's3://runs/run1/restart_domain.slf', 300.0, 'run1')
    text = _render('telemac_dye_release', model,
                   {'initial_state': state, 'until_step': 10, 'until_time': '6h', 'time_limit': 60}, Form({}, False))
    assert "m.initial_state = c.runs['run1'].state()" in text
    assert "m.run(until_step=10, until_time='6h', time_limit=60)" in text


@pytest.mark.usefixtures('inline_runner')
def test_sdk_segment_plan_and_run_keep_the_controls_and_state(monkeypatch, tmp_path):
    from trid3nt import case
    from trid3nt.engines.telemac.authoring import initial_state
    from tests.sdk.test_fill_deck import _ZERO_FETCH, _planned

    _planned(monkeypatch)
    monkeypatch.setattr(initial_state, 'saved_time', lambda uri: 100.0)
    c = case(tmp_path / 'case')
    model = c.model('telemac_dye_release', **{**_ZERO_FETCH, 'TIME_STEP': 1.0})
    plan = model.run(plan=True, until_step=100)
    assert plan.form.checked, plan.form.refusal
    assert 'm.run(until_step=100)' in (c.root / 'case.py').read_text()
    result = model.run(until_step=100)
    assert result.code is None
    assert result.record['stop']['reason'] == 'until_step'
    assert result.record['stop']['at_step'] == 100
    assert c.runs[-1].state().at_time == 100.0
    model.initial_state = c.runs[-1].state()
    continuation = model.run(plan=True, until_time=300.0)
    assert continuation.form.checked, continuation.form.refusal
    script = (c.root / 'case.py').read_text()
    assert '.state()' in script and 'until_time=300.0' in script
    monkeypatch.setattr(initial_state, 'saved_time', lambda uri: 300.0)
    continued = model.run(until_time=300.0)
    assert continued.code is None
    assert continued.record['stop']['reason'] == 'until_time'
    assert c.runs[-1].state().at_time == 300.0


@pytest.mark.usefixtures('inline_runner')
def test_segment_refuses_if_the_saved_state_did_not_reach_the_limit(monkeypatch, tmp_path):
    from trid3nt import case
    from trid3nt.engines.telemac.authoring import initial_state
    from tests.sdk.test_fill_deck import _ZERO_FETCH, _planned

    _planned(monkeypatch)
    monkeypatch.setattr(initial_state, 'saved_time', lambda uri: 99.0)
    model = case(tmp_path / 'case').model('telemac_dye_release', **{**_ZERO_FETCH, 'TIME_STEP': 1.0})
    result = model.run(until_step=100)
    assert result.code == 'SEGMENT_TIME_UNREACHED'
