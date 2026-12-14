"""SYNTHETIC OFFLINE VERIFICATION of the plan checklist: every open slot in one plan, the resolved ones pinned beside
the refused, `...` rows and refused rows together, and the run keeping its first refusal."""

import json
from pathlib import Path

import pytest

from trid3nt import case
from trid3nt.runtime import fill
from trid3nt.runtime.errors import StepFailedError
from trid3nt.runtime.workflow import Workflow
from trid3nt.sources._router.registration import get_spec

_TEMPLATE = "telemac_dye_release"
_VALUES = dict(
    release=[-122.669784, 45.518485], spill_duration_s=300, event_time="2025-04-01T00:00:00Z",
    mesh_resolution_m=40, DURATION=1800, discharge=56.6, level=0,
    domain=[[-122.6769, 45.5153], [-122.6615, 45.5153], [-122.6615, 45.5198], [-122.6769, 45.5198]],
)
_BOX = [-82.43, 42.97, -82.38, 43.01]
_DEM = "usgs.three_dep.one_3_arcsec"


class _Fetches(list):
    """The fetches the stub answered, and the slots whose fetch it fails upstream."""

    down: set


@pytest.fixture
def fetched(monkeypatch):
    from trid3nt.engines.telemac.workflow import TelemacWorkflow

    monkeypatch.setattr(TelemacWorkflow, "prepare", Workflow.prepare)
    monkeypatch.setattr(fill, "_RANKED", {})
    calls = _Fetches()
    calls.down = set()

    async def fetch(_env, decl, source, request):
        calls.append((decl.name, source, dict(request)))
        if decl.name in calls.down:
            raise StepFailedError(f"{source} is down.", error_code="UPSTREAM_DOWN")
        return 4.0

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    rows = [(_DEM, row) for row in get_spec(_DEM).coverage]
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: rows)
    return calls


def _plan(tmp_path, *lines, values=_VALUES, plan=True):
    path = tmp_path / "case" / "case.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ("from pathlib import Path\nfrom trid3nt import case, find\nc = case(Path(__file__).parent)\n"
            f"m = c.model({_TEMPLATE!r}, **{values!r})\n" + "\n".join(lines) + f"\nresult = m.run(plan={plan})\n")
    path.write_text(body)
    namespace = {"__file__": str(path)}
    exec(compile(body, str(path), "exec"), namespace)
    return namespace["result"], path


def _rows(result):
    return {row.name: row for row in result.form.checklist}


def _graph(path):
    return json.loads((path.parent / "trid3nt.lock").read_text())["chains"]["models"]


def test_two_independent_slots_both_refused_are_both_rows_in_one_plan(fetched, tmp_path):
    fetched.down.add("bed")
    result, _ = _plan(tmp_path, "m.bed = find('terrain').fetch(1)", "m.level = find('water level series').fetch(4)")
    rows = _rows(result)
    assert (rows["bed"].state, rows["bed"].code) == ("refused", "UPSTREAM_DOWN")
    assert (rows["level"].state, rows["level"].code) == ("needs pick", "CASE_CHOICE_RANK")
    assert not result.form.ready and result.form.deck is None
    text = repr(result.form)
    assert "bed: refused UPSTREAM_DOWN" in text and "level: needs pick CASE_CHOICE_RANK" in text
    assert "checklist: 2 of 2 open" in text


def test_a_resolved_slot_beside_a_refused_one_is_pinned_and_a_replay_reuses_it(fetched, tmp_path):
    result, path = _plan(tmp_path, "m.bed = find('terrain').fetch(1)", "m.level = find('water level series').fetch(4)")
    rows = _rows(result)
    assert rows["bed"].state == "resolved" and rows["bed"].detail.startswith(f"{_DEM} pin ")
    assert rows["level"].open and [name for name, _, _ in fetched] == ["bed"]
    held = _graph(path)[_TEMPLATE]
    assert held["slots"]["bed"] in held["links"] and len(held["links"]) >= 2
    exec(compile(path.read_text(), str(path), "exec"), {"__file__": str(path)})
    assert len(fetched) == 1


def test_a_slot_waiting_on_a_refused_one_is_blocked_naming_it_and_keeps_its_pin(fetched, tmp_path):
    result, path = _plan(tmp_path, "m.bed = find('terrain').fetch(1)")
    assert result.form.ready and len(fetched) == 1
    values = {name: value for name, value in _VALUES.items() if name not in ("domain", "release")}
    result, path = _plan(tmp_path, "m.bed = find('terrain').fetch(1)", "m.release = ...", values=values)
    rows = _rows(result)
    assert rows["release"].state == "needs value" and rows["domain"].state == "refused"
    assert (rows["bed"].state, rows["bed"].detail) == ("blocked", "on domain")
    assert rows["discharge"].state == "blocked" and "bed: blocked FILL_NOT_READY on domain" in repr(result.form)
    assert _graph(path)[_TEMPLATE]["links"] and len(fetched) == 1
    result, _ = _plan(tmp_path, "m.bed = find('terrain').fetch(1)")
    assert result.form.ready and len(fetched) == 1


def test_value_rows_and_refused_rows_share_one_plan(fetched, tmp_path):
    result, path = _plan(tmp_path, "m.bed = find('terrain').fetch(1)", "m.level = find('water level series').fetch(4)",
                         "m.discharge = ...")
    rows = _rows(result)
    assert rows["discharge"].state == "needs value" and rows["discharge"].code == "CASE_VALUE_REQUIRED"
    assert "case.py:" in rows["discharge"].detail
    assert rows["bed"].state == "resolved" and rows["level"].state == "needs pick"
    assert result.code == "CASE_VALUE_REQUIRED" and "pick(4)" in result.sentence
    assert "discharge" not in result.form.verdicts and not result.form.ready


def test_an_all_resolved_plan_reads_ready(fetched, tmp_path):
    result, _ = _plan(tmp_path, "m.bed = find('terrain').fetch(1)")
    assert result.form.ready and result.code is None
    assert [row.state for row in result.form.checklist] == ["resolved"]
    assert "Form ready=True" in repr(result.form) and "checklist: all resolved" in repr(result.form)


def test_case_scope_links_are_rows_the_resolved_ones_pinned(fetched, tmp_path):
    lines = ("m.bed = find('terrain').fetch(1)",
             f"elevation = find('terrain', place={_BOX!r}).fetch({_DEM!r})",
             f"streams = find('terrain', place={_BOX!r}).fetch(7)",
             f"rain = find('rain over Des Moines last June').fetch({_DEM!r})")
    result, path = _plan(tmp_path, *lines)
    rows = _rows(result)
    assert rows["elevation"].state == "resolved" and rows["elevation"].detail.startswith(f"{_DEM} pin ")
    assert rows["streams"].state == "needs pick" and rows["streams"].code == "CASE_CHOICE_RANK"
    assert rows["rain"].state == "needs value" and "state find." in rows["rain"].detail
    assert [row.name for row in result.form.checklist].count("rain") == 1
    assert result.code == "CASE_VALUE_REQUIRED" and not result.form.ready
    before = len(fetched)
    exec(compile(path.read_text(), str(path), "exec"), {"__file__": str(path)})
    assert len(fetched) == before


def test_a_run_still_stops_at_the_first_refusal_and_lists_nothing(fetched, tmp_path):
    result, _ = _plan(tmp_path, "m.bed = find('terrain').fetch(1)", "m.level = find('water level series').fetch(4)",
                      plan=False)
    assert result.code == "CASE_CHOICE_RANK" and result.form.checklist == ()
    fetched.clear()
    other = tmp_path / "gaps"
    result, _ = _plan(other, "m.bed = find('terrain').fetch(1)", "m.discharge = ...", plan=False)
    assert result.code == "CASE_VALUE_REQUIRED" and result.form.checklist == () and not fetched
