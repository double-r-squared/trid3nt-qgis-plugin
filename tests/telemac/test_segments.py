"""SYNTHETIC OFFLINE: TELEMAC segment limits and refusal paths."""

import pytest

from trid3nt.entries import CATALOGS
from trid3nt.engines.telemac.errors import TelemacError
from trid3nt.engines.telemac.workflow import _SETTLED
from trid3nt.runtime.fill import Fill


def _workflow():
    return CATALOGS['template']['telemac_dye_release'].fn.workflow


def _run(step=1.0, duration=3600.0, start=0.0):
    return {_SETTLED: {'server_facts': {'duration_s': duration},
                       'keywords': {'TIME_STEP': step, 'DURATION': duration}, 'start_time_s': start}}


def test_step_limit_shortens_only_this_segment():
    run = _run(step=0.7)
    deck = _workflow()._segment(run, {}, {'until_step': 200})
    assert deck['DURATION'] == pytest.approx(140.0)
    assert deck['NUMBER_OF_TIME_STEPS'] == 200
    assert run['stop']['reason'] == 'until_step'


def test_limit_after_the_model_end_is_a_natural_end():
    run = _run()
    assert _workflow()._segment(run, {}, {'until_step': 100000})['DURATION'] == 3600
    assert run['stop']['reason'] == 'end'


def test_stated_time_step_and_output_cadence_are_honoured():
    wf = _workflow()
    cadence = wf.steering.CADENCE
    run = _run(step=0.7)
    deck = wf._segment(run, {'TIME_STEP': 2.0, cadence: 500}, {'until_step': 100})
    assert deck['DURATION'] == 200 and deck[cadence] == 100
    assert run[_SETTLED]['server_facts']['duration_s'] == 200


def test_time_limit_bounds_the_printout_cadence_to_the_segment():
    wf = _workflow()
    cadence = wf.steering.CADENCE
    deck = wf._segment(_run(step=2.0), {cadence: 500}, {'until_time': 200.0})
    assert deck[cadence] == 100


def test_variable_step_refuses_the_step_limit():
    with pytest.raises(TelemacError, match='until_step'):
        _workflow()._segment(_run(), {'VARIABLE TIME-STEP': True}, {'until_step': 5})


@pytest.mark.parametrize('bad', [0, -3, True, 2.5, '7'])
def test_invalid_step_count_refuses(bad):
    wf = _workflow()
    refused = wf.judged(Fill(workflow=wf, carried={'until_step': bad}))
    assert refused['until_step'].code == 'UNTIL_STEP_INVALID'


def test_segment_shorter_than_the_engine_minimum_refuses():
    with pytest.raises(TelemacError, match='segment duration'):
        _workflow()._segment(_run(step=0.7), {}, {'until_step': 40})
