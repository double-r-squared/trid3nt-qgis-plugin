"""SYNTHETIC VERIFICATION ONLY. Two steady states on a flat aquifer."""

import json
import runpy

import pytest

from trid3nt import case, templates
from trid3nt.assist.codegen import _render
from trid3nt.workspace.model import Form

_DRAW = "modflow_pumping_drawdown"
_RIVER = "modflow_streamflow_depletion"


@pytest.mark.parametrize("name", [_DRAW, _RIVER, "modflow_water_table", "modflow_plume"])
def test_triangle_area_is_stated_and_overridable(name, tmp_path):
    area = templates.document(name).values["maximum_area"]
    assert area["reason"] and area["value"] == 6000
    assert templates.get(name).fn.workflow.input("maximum_area").default == 6000
    assert case(tmp_path).model(name, maximum_area=3000).maximum_area == 3000


@pytest.mark.parametrize("name", [_DRAW, _RIVER])
def test_case_script_plans_both_steady_states(name, tmp_path, monkeypatch):
    west, south, east, north = -93.66, 41.67, -93.65, 41.68
    domain = [[west, south], [east, south], [east, north], [west, north]]
    observe = json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-93.654, 41.675]},
         "properties": {"site_id": "TEST", "value": 2., "unit": "m", "quantity": "water_table_depth"}}]})
    args = dict(domain=domain, event_time="none", bed=0., thickness=20., conductivity=5.,
                water_table=-2., well=[-93.655, 41.675], well_rate=-10., observe=observe)
    if name == _RIVER:
        args.update(recharge=.0001, streams=[[west, 41.673], [east, 41.673]],
                    river_areas=json.dumps({"type": "Polygon", "coordinates": [
                        [[west, 41.672], [east, 41.672], [east, 41.674], [west, 41.674], [west, 41.672]]]}),
                    river_leakance=.1, river_bottom={"depth": 1.})
    root = tmp_path / "case"
    model = case(root).model(name)
    text = _render(name, model, args, Form({}, ready=True))
    script = root / "case.py"
    script.write_text(text.replace("m.run()", "m.run(plan=True)"))
    monkeypatch.chdir(root)
    form = runpy.run_path(str(script), run_name="__main__")["result"].form
    assert form.ready and form.checked, form.refusal
    work = root / "cache" / "modflow" / form.deck.run_id
    assert "NPER  2" in (work / "trid3nt.tdis").read_text().upper()
    assert "-10" in (work / "wel.ts").read_text()
    assert (work / "gwf.riv").exists() == (name == _RIVER)


@pytest.mark.parametrize("name", [_DRAW, _RIVER])
def test_pumping_needs_a_site_and_rate(name, tmp_path):
    model = case(tmp_path).model(name, event_time="none")
    form = model.run(plan=True).form
    assert form["well"].code == "POINT_REQUIRED"
    assert form["well_rate"].code and form["well_rate"].value is None
    assert not form.ready
    if name == _RIVER:
        assert not model._workflow.input("river_areas").empty_allowed
