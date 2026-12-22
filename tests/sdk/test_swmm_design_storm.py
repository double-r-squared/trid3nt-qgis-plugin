"""SYNTHETIC VERIFICATION ONLY. Small network using EPA Example 1's first six hourly TS1 values."""

import runpy

import pytest

from trid3nt import case, templates
from trid3nt.assist.codegen import _render
from trid3nt.engines.swmm.authoring import pattern, tables
from trid3nt.engines.swmm.errors import SwmmError
from trid3nt.engines.swmm.modules.outputs import flooding, products
from trid3nt.workspace.model import Form

_NAME = "swmm_design_storm_flooding"
_NETWORK = """[OPTIONS]
FLOW_UNITS CFS
START_DATE 01/01/1998
END_DATE 01/02/1998
[RAINGAGES]
RG1 INTENSITY 1:00 1.0 TIMESERIES TS1
[TIMESERIES]
TS1 0:00 0
TS1 1:00 0.25
TS1 2:00 0.5
TS1 3:00 0.8
TS1 4:00 0.4
TS1 5:00 0.1
[SUBCATCHMENTS]
S RG1 J 1 80 100 1 0
[SUBAREAS]
S 0.01 0.1 0 0 25 OUTLET
[INFILTRATION]
S 3 0.5 4 7 0
[JUNCTIONS]
J 10 1
[OUTFALLS]
O 0 FREE NO
[CONDUITS]
C J O 100 0.013 0 0
[XSECTIONS]
C CIRCULAR 0.2 0 0 0 1
[COORDINATES]
J -78 38
O -78 37.99
"""


@pytest.fixture
def inp(tmp_path):
    path = tmp_path / "network.inp"
    path.write_text(_NETWORK)
    return str(path)


def test_case_script_replays_and_solves_the_checked_deck(tmp_path, monkeypatch, inp):
    from swmm.toolkit import solver

    assert "lookup_precip_return_period" in templates.source(_NAME).decode()
    root = tmp_path / "case"
    model = case(root).model(_NAME)
    args = dict(inp=inp, epsg=4326, pattern_gage="RG1", depth_inches=6., REPORT_STEP="00:15:00")
    text = _render(_NAME, model, args, Form({}, ready=True))
    script = root / "case.py"
    script.write_text(text.replace("m.run()", "m.run(plan=True)"))
    monkeypatch.chdir(root)
    form = runpy.run_path(str(script), run_name="__main__")["result"].form
    assert form.ready and form.checked, form.refusal
    work = root / "cache" / "swmm" / form.deck.run_id
    assert (work / "supplied.inp").read_text() == _NETWORK
    deck = work / "run.inp"
    gage, _, weights, hours = pattern(tables(deck.read_text()), "RG1")
    assert gage[1] == "VOLUME" and hours == 6 and sum(weights) == pytest.approx(6)
    assert weights[3] == pytest.approx(6 * .8 / 2.05)
    report, binary = tmp_path / "test.rpt", tmp_path / "test.out"
    solver.swmm_run(str(deck), str(report), str(binary))
    items = products(report.read_text(encoding="latin1"), binary, {"J": [-78, 38], "O": [-78, 37.99]},
                     templates.document(_NAME).outputs.captions)
    node = items[0].product.features["features"][0]["properties"]
    assert node["hours_flooded"] > 0 and node["flood_volume"] > 0
    assert len(items) == 3
    for item in items[1:]:
        assert len(item.product.payload["vega_lite_spec"]["data"]["values"]) == 96


def test_fetch_uses_pattern_duration_and_source_axis_order(tmp_path, monkeypatch, inp):
    from importlib import import_module

    def lookup(*, location, duration_hours, return_period_years):
        assert location == (38, -78) and duration_hours == 6 and return_period_years == 10
        return {"precip_inches": 1.0, "source": "noaa-atlas14-pfds"}

    monkeypatch.setattr(import_module("trid3nt.sources.climate.lookup_precip_return_period.lookup_precip_return_period"),
                        "lookup_precip_return_period", lookup)
    (tmp_path / "network.inp").write_text(_NETWORK.replace("CFS", "CMS"))
    root = tmp_path / "case"
    model = case(root).model(_NAME)
    args = dict(inp=inp, epsg=4326, pattern_gage="RG1", latitude=38., longitude=-78., return_period_years=10)
    script = root / "case.py"
    script.write_text(_render(_NAME, model, args, Form({}, ready=True)))
    form = runpy.run_path(str(script))["m"].run(plan=True).form
    assert form.checked, form.refusal
    deck = tmp_path / "case" / "cache" / "swmm" / form.deck.run_id / "run.inp"
    assert sum(pattern(tables(deck.read_text()), "RG1")[2]) == pytest.approx(25.4)


def test_missing_inputs_and_bad_series_refuse(tmp_path):
    form = case(tmp_path / "case").model(_NAME).run(plan=True).form
    assert not form.ready
    assert all(k in form.refusal[1] for k in ("inp", "epsg", "pattern_gage", "depth_inches"))
    for bad in ("TS1 4:00 -1", "TS1 8:00 0.4", "TS1 4:00 nan"):
        with pytest.raises(SwmmError, match="pattern_gage"):
            pattern(tables(_NETWORK.replace("TS1 4:00 0.4", bad)), "RG1")


def test_only_an_explicit_no_flood_report_is_dry():
    with pytest.raises(SwmmError):
        flooding("", {"J": [0, 0]}, False)
    points = flooding("Node Flooding Summary\n*****\nNo nodes were flooded.", {"J": [0, 0]}, True)
    assert points["features"][0]["properties"]["hours_flooded"] == 0


def test_bare_deck_keeps_native_rainfall(tmp_path, inp):
    form = case(tmp_path / "case").model("swmm", inp=inp).run(plan=True).form
    assert form.checked, form.refusal
    deck = tmp_path / "case" / "cache" / "swmm" / form.deck.run_id / "run.inp"
    assert deck.read_text() == _NETWORK
