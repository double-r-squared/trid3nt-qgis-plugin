"""Offline absence behavior for declared empty-allowed inputs."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from trid3nt.inputs.input import Input
from trid3nt.runtime import fill


def test_a_declared_empty_input_accepts_no_matching_source(monkeypatch):
    row = replace(Input(empty_allowed=True).find("hydrography", of="waterbodies"), name="waterbodies")
    async def probe(*args, **kwargs):
        return SimpleNamespace(sentence="nothing here"), None
    async def nothing(*args, **kwargs):
        return None
    monkeypatch.setattr(fill, "_probe", probe)
    monkeypatch.setattr(fill, "_somewhere_to_ask", nothing)
    monkeypatch.setattr(fill, "_beside", nothing)
    monkeypatch.setitem(fill._RANKED, "takes", lambda choice: True)
    assert asyncio.run(fill._matched(fill._Env(data={"waterbodies": row}), row)) is None


def test_only_declared_empty_slots_keep_an_explicit_none(tmp_path):
    from trid3nt import case
    m = case(tmp_path).model("modflow_water_table")
    m.waterbodies = None
    assert "waterbodies" in m._stated and m._stated["waterbodies"] is None
    assert "waterbodies" not in m._chains


def test_an_explicit_empty_is_not_refetched_and_replays(tmp_path, monkeypatch):
    from trid3nt import case
    from trid3nt.assist.codegen import draft
    from trid3nt.workspace import Form

    model = case(tmp_path).model("modflow_water_table")
    model.waterbodies = None
    model._refresh_interface()
    row = model._workflow.input("waterbodies")
    assert row.empty_allowed
    async def forbidden(*args, **kwargs):
        raise AssertionError("explicit absence must not fetch")
    monkeypatch.setattr(fill, "_produce", forbidden)
    state = fill.Fill(model._workflow)
    result = asyncio.run(fill.fill(state, {"waterbodies": None}))
    assert result.inputs["waterbodies"].state == fill.ACCEPTED
    assert result.inputs["waterbodies"].value is None
    assert fill.production(result).run["waterbodies"] is None
    source = draft(model, {"waterbodies": None}, Form({}, ready=False))
    assert "m.waterbodies = None" in source.body.decode()


def test_empty_find_is_pinned_to_none_and_replayed(tmp_path):
    import runpy
    from trid3nt.assist.codegen import pin_empty

    path = tmp_path / "case.py"
    path.write_text(
        "from pathlib import Path\nfrom trid3nt import case, find\n"
        "c = case(Path(__file__).parent)\n"
        "m = c.model('modflow_water_table')\n"
        "m.waterbodies = find('hydrography', of='waterbodies', geometry='polygon')\n"
    )
    m = runpy.run_path(str(path))["m"]
    m._refresh_interface()
    state = fill.Fill(m._workflow, inputs={"waterbodies": fill.Verdict(fill.ACCEPTED, None)})
    assert pin_empty(m, state)
    assert "m.waterbodies = None  # none within the domain" in path.read_text()
    assert m._stated["waterbodies"] is None and "waterbodies" not in m._plan
    replay = runpy.run_path(str(path))["m"]
    assert replay._stated["waterbodies"] is None and "waterbodies" not in replay._plan


def test_empty_allowed_does_not_hide_a_failed_source(monkeypatch):
    from trid3nt.sources._router.errors import RouterUpstreamError, router_upstream_error

    row = replace(Input(empty_allowed=True).find("hydrography", of="waterbodies"), name="waterbodies")
    choice = SimpleNamespace(picked="fixture", rows=[])
    async def need(*args, **kwargs):
        return None
    async def ask(*args, **kwargs):
        return {}
    async def failed(*args, **kwargs):
        raise router_upstream_error("FIXTURE", "failed", retryable=False)
    monkeypatch.setattr(fill, "_need", need)
    monkeypatch.setattr(fill, "_ask_for", ask)
    monkeypatch.setattr(fill, "_produce", failed)
    monkeypatch.setattr(fill, "_takes", lambda *args: True)
    monkeypatch.setattr(fill, "match", lambda *args: choice)
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: [])
    with pytest.raises(RouterUpstreamError):
        asyncio.run(fill._probe(fill._Env(data={}), row, "hydrography", "waterbodies"))


def test_planning_pins_empty_before_repeating_the_fill(tmp_path, monkeypatch):
    import runpy
    import trid3nt.assist.codegen as codegen
    from trid3nt.workspace.model import Model

    path = tmp_path / "case.py"
    path.write_text(
        "from pathlib import Path\nfrom trid3nt import case, find\n"
        "c = case(Path(__file__).parent)\n"
        "m = c.model('modflow_water_table')\n"
        "m.river_areas = find('hydrography', of='river areas', geometry='polygon')\n"
    )
    m = runpy.run_path(str(path))["m"]
    calls = []
    async def filling(self, warning, rows=None):
        calls.append(dict(self._stated))
        state = fill.Fill(self._workflow, inputs={"river_areas": fill.Verdict(fill.ACCEPTED, None)})
        return state, None, None
    async def materialize(*args):
        return None
    monkeypatch.setattr(Model, "_filling", filling)
    monkeypatch.setattr(codegen, "materialize", materialize)
    asyncio.run(m._plan_run(None))
    assert calls == [{}, {"river_areas": None}]
    assert "m.river_areas = None  # none within the domain" in path.read_text()
    path.write_text(path.read_text().replace("m.river_areas = None  # none within the domain\n", ""))
    replay = runpy.run_path(str(path))["m"]
    assert "river_areas" not in replay._stated
    assert replay._workflow.input("river_areas").data_class == "hydrography"


def test_missing_ellipsis_remains_distinct_from_empty(tmp_path):
    from trid3nt import case
    model = case(tmp_path).model("modflow_water_table")
    model.waterbodies = ...
    assert "waterbodies" in model._missing
    assert "waterbodies" not in model._stated


def test_both_templates_declare_empty_polygons():
    from trid3nt.templates import get
    for template in ("modflow_water_table", "modflow_plume"):
        workflow = get(template).fn.workflow
        for name in ("waterbodies", "river_areas"):
            row = workflow.input(name)
            assert row.empty_allowed
            assert row.data_class == "hydrography"


def test_a_wrapped_typed_empty_is_an_absence(monkeypatch):
    from trid3nt.sources._router.errors import router_empty_error

    row = replace(Input(empty_allowed=True).find("hydrography", of="waterbodies"), name="waterbodies")
    choice = SimpleNamespace(picked="fixture", rows=[], sentence="source covers")
    empty = SimpleNamespace(picked="", rows=[], sentence="none within the domain")
    async def need(*args, **kwargs):
        return None
    async def ask(*args, **kwargs):
        return {}
    def fetch(**kwargs):
        raise router_empty_error("FIXTURE", "empty")
    monkeypatch.setattr(fill, "_need", need)
    monkeypatch.setattr(fill, "_ask_for", ask)
    monkeypatch.setattr(fill, "_load", lambda runner: fetch)
    monkeypatch.setattr(fill, "_takes", lambda answer, named: bool(answer.picked))
    monkeypatch.setattr(fill, "match", lambda *args: choice)
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: [])
    monkeypatch.setattr(fill, "dropped_from", lambda *args: empty)
    monkeypatch.setattr(fill, "slot_choice", lambda choice: None)
    result = asyncio.run(fill._probe(fill._Env(data={}), row, "hydrography", "waterbodies"))
    assert result == (empty, None)


def test_an_upstream_failure_on_an_empty_slot_is_a_refused_row_and_the_fill_goes_on(tmp_path, monkeypatch):
    from trid3nt import case
    from trid3nt.sources._router.errors import router_upstream_error
    from trid3nt.workspace.checklist import REFUSED, of_verdict

    model = case(tmp_path).model("modflow_water_table")
    model._refresh_interface()
    answered = []

    async def row(state, decl, value):
        if decl.name == "waterbodies":
            raise router_upstream_error("NHD_HR", "HTTP 504", retryable=True)
        answered.append(decl.name)

    monkeypatch.setattr(fill, "_row", row)
    state = fill.Fill(model._workflow)
    rows = {held.name: held for held in model._workflow.inputs if held.is_row}
    for name, held in rows.items():
        asyncio.run(fill._answer(state, name, held, None))
    verdict = state.inputs["waterbodies"]
    assert verdict.state == fill.REJECTED and verdict.code == "NHD_HR_UPSTREAM_ERROR"
    assert "HTTP 504" in verdict.reason and len(answered) == len(rows) - 1
    held = of_verdict("waterbodies", verdict)
    assert held.state == REFUSED and held.code == "NHD_HR_UPSTREAM_ERROR"


def test_an_upstream_failure_on_a_slot_that_may_not_be_empty_still_raises(tmp_path, monkeypatch):
    from trid3nt import case
    from trid3nt.sources._router.errors import RouterUpstreamError, router_upstream_error

    model = case(tmp_path).model("modflow_water_table")
    model._refresh_interface()
    held = next(row for row in model._workflow.inputs if row.is_row and not row.empty_allowed)

    async def row(state, decl, value):
        raise router_upstream_error("NHD_HR", "HTTP 504", retryable=True)

    monkeypatch.setattr(fill, "_row", row)
    with pytest.raises(RouterUpstreamError):
        asyncio.run(fill._answer(fill.Fill(model._workflow), held.name, held, None))
