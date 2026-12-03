import pytest

from trid3nt.inputs import rain as rain_module
from trid3nt.inputs.temporal import Series


def test_design_storm_and_clocked_series_are_rain_values():
    design = rain_module.DesignStorm(mm_per_day=24.0)
    assert rain_module.rain(design) == design
    measured = rain_module.rain(Series([0, 900], [1, 2], units="mm"))
    assert measured.interval_s == 900


def test_bare_rain_list_refuses_for_its_step():
    with pytest.raises(Exception, match="step"):
        rain_module.rain([1, 2])


def test_json_rain_values_carry_their_rate_or_step():
    assert rain_module.rain({"mm_per_day": 24.0, "hours": 2.0}) == rain_module.DesignStorm(24.0, 2.0)
    assert rain_module.rain({"values": [1, 2], "step_s": 900}).interval_s == 900


@pytest.mark.asyncio
async def test_unstated_rain_refuses_at_the_slot_with_accepted_forms(monkeypatch):
    from trid3nt.runtime import fill
    from trid3nt.workspace.case import _workflow

    row = _workflow("telemac_rain_on_grid").input("rain")
    monkeypatch.setattr(fill, "_RANKED", {})
    with pytest.raises(Exception, match="rain.*Series.*DesignStorm"):
        await fill._produce(fill._Env(data={"rain": row}), row)


@pytest.mark.asyncio
async def test_unclocked_list_refuses_at_the_rain_slot():
    from trid3nt.runtime import fill
    from trid3nt.workspace.case import _workflow

    workflow = _workflow("telemac_rain_on_grid")
    rain = workflow.input("rain")
    env = fill._Env(data={"rain": rain, "domain": workflow.input("domain")}, supplied={"rain": [1, 2]})
    with pytest.raises(Exception, match="step"):
        await fill._produce(env, rain)
