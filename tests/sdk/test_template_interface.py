"""Offline checks of model values, using fixture geometry without solving it."""

import json

import pytest

from trid3nt import case, find
from trid3nt.inputs.bound_domain import Domain, bind_domain, reset_domain
from trid3nt.inputs.point import Point
from trid3nt.templates import get


_RING = [[-83.41, 35.05], [-83.40, 35.05], [-83.40, 35.06], [-83.41, 35.06], [-83.41, 35.05]]
_POLYGON = {"type": "Polygon", "coordinates": [_RING]}


@pytest.mark.parametrize("kind", ["polygon", "box", "layer"])
def test_explicit_domain_overrides_a_search_on_the_bare_entry(tmp_path, kind):
    c = case(tmp_path / "case")
    m = c.telemac2d()
    m.domain = find(data_class="hydrography", kind="basin")
    if kind == "layer":
        layer = tmp_path / "domain.geojson"
        layer.write_text(json.dumps(_POLYGON))
        m.domain = str(layer)
    elif kind == "box":
        m.domain = [-83.41, 35.05, -83.40, 35.06]
        assert m.domain == _POLYGON
    else:
        m.domain = _POLYGON

    verdict = m.run(plan=True).form["domain"]
    assert verdict.value.bbox == (-83.41, 35.05, -83.40, 35.06)
    assert verdict.origin.value == "user"
    assert verdict.value.geometry["type"] == "Polygon"


def test_required_point_uses_its_description_and_does_not_take_the_view(tmp_path):
    c = case(tmp_path / "case")
    m = c.telemac_rain_on_grid(event_time="none")
    row = m._workflow.input("pour_point")
    ambient = bind_domain(Domain(bbox=(-83.41, 35.05, -83.40, 35.06), geometry=_POLYGON))
    try:
        form = m.run(plan=True).form
    finally:
        reset_domain(ambient)
    assert row.type is Point
    assert form["pour_point"].value is None
    assert form["pour_point"].code == "POINT_REQUIRED"
    assert form["pour_point"].reason == f"State pour_point. {row.desc}"
    assert form.verdicts.get("domain") is None
    assert "pour_point" not in {row.name for row in c.telemac2d()._workflow.inputs}


@pytest.mark.parametrize("entry", ["mf6_gwf", "modflow_water_table"])
def test_explicit_transport_detach_refuses_qualified_values(tmp_path, entry):
    c = case(tmp_path / "case")
    m = getattr(c, entry)()
    m.Transport = {"slots": {}}
    m.gwt.IC_STRT = 0.0
    assert m.run(plan=True).form["Transport"].state != "rejected"
    m.Transport = None
    verdict = m.run(plan=True).form["Transport"]
    assert verdict.code == "MODFLOW_COUPLING_REFUSED"
    assert "gwt: IC_STRT" in verdict.reason
    m.gwt.IC_STRT = None
    assert "Transport" not in m.run(plan=True).form.verdicts


def test_native_telemac_detach_refuses_the_qualified_values(tmp_path):
    m = case(tmp_path).telemac2d()
    m["COUPLING WITH"] = "WAQTEL"
    m.WATER_QUALITY_PROCESS = 1
    m.waqtel.WATER_DENSITY = 1000.0
    assert "coupling" not in m.run(plan=True).form.verdicts
    m["COUPLING WITH"] = None
    verdict = m.run(plan=True).form["coupling"]
    assert verdict.code == "TELEMAC_COUPLING_REFUSED"
    assert "waqtel: WATER_DENSITY" in verdict.reason


def test_named_template_and_legacy_constructor_hold_the_same_model(tmp_path):
    c = case(tmp_path / "named")
    named = c.model("telemac_rain_on_grid")
    legacy = c.telemac_rain_on_grid()
    assert named._template == legacy._template
    assert named.version == legacy.version


def test_model_plan_expands_the_selected_template_and_keeps_user_statements(tmp_path, monkeypatch):
    from trid3nt.assist.selection import Candidate
    from trid3nt.workspace import pending
    from trid3nt.workspace.model import Form, Model, Result

    asked = []

    def rank(kind, intent):
        asked.append((kind, intent))
        return [Candidate("telemac_rain_on_grid", "rain on a mesh"), Candidate("telemac2d", "native flow")]

    async def checked(self, *, plan, settings, source=None):
        assert plan
        assert self._template.key == "telemac2d"
        if source is not None:
            source.write()
        return Result(form=Form({}, False))

    monkeypatch.setattr(pending, "candidates", rank)
    monkeypatch.setattr(Model, "_run", checked)
    path = tmp_path / "case.py"
    script = (
        "from pathlib import Path\n"
        "from trid3nt import case, select\n"
        "c = case(Path(__file__).parent)\n"
        "étude = 1; m = c.model(template=select(2), intent='flow')  # user note\n"
        "m.DURATION = 300\n"
        "result = m.run(plan=True)\n"
    )
    path.write_text(script)
    namespace = {"__file__": str(path)}
    exec(compile(script, str(path), "exec"), namespace)
    assert namespace["result"].code is None
    assert asked == [("template", "flow")]
    expanded = path.read_text()
    assert "étude = 1; m = c.model('telemac2d'" in expanded
    assert "# user note" in expanded and "# rank 2 of 2: native flow" in expanded
    assert "m.DURATION = 300" in expanded and "result = m.run(plan=True)" in expanded
    assert "intent=" not in expanded and "select(2)" not in expanded
    exec(compile(expanded, str(path), "exec"), {"__file__": str(path)})
    assert asked == [("template", "flow")]


def test_edited_pending_template_refuses_before_ranking_again(tmp_path, monkeypatch):
    from trid3nt.workspace import pending

    def rank(*args):
        pytest.fail("An edited declaration must refuse before ranking its stale choice.")

    monkeypatch.setattr(pending, "candidates", rank)
    path = tmp_path / "case.py"
    script = (
        "from pathlib import Path\n"
        "from trid3nt import case, select\n"
        "c = case(Path(__file__).parent)\n"
        "m = c.model(template=select(1), intent='flow')\n"
    )
    path.write_text(script)
    namespace = {"__file__": str(path)}
    exec(compile(script, str(path), "exec"), namespace)
    edited = script.replace("flow", "rain")
    path.write_text(edited)
    result = namespace["m"].run(plan=True)
    assert result.code == "CASE_SCRIPT_CHANGED"
    assert path.read_text() == edited


def test_copy_and_overrides_run_through_the_same_interface(tmp_path):
    c = case(tmp_path)
    path = c.export_template("telemac_rain_on_grid")
    assert not c.lock.data["models"]
    assert c.copy_template("telemac_rain_on_grid") == path
    source = path.read_text().replace("m.DURATION = 43200.0", "m.DURATION = 600.0")
    path.write_text(source)
    m = c.model(path, DURATION=1200.0)
    assert m.DURATION == 1200.0
    m.DURATION = None
    assert m.DURATION == 600.0
    assert m._workflow.input("bed").data_class == "terrain"
    assert ".steps(" not in source
    assert c.telemac_rain_on_grid().DURATION == 43200.0

    scope = {"c": c, "find": find}
    exec(compile(source, str(path), "exec"), scope)
    bare = scope["m"]
    state = bare._configuration()
    reopened = c.telemac2d(**state["inputs"])
    reopened._restore_configuration(state)
    assert reopened.version == bare.version
    assert reopened._workflow.steering.ASSERTED["rating"] == {"measured": "outlet"}
    assert reopened._workflow.input("domain").span_km == 15.0


def test_legacy_pilot_pin_reads_its_typed_inputs(tmp_path):
    name = "telemac_rain_on_grid"
    source = b"""
import sys
from trid3nt_contracts.tool_registry import AtomicToolMetadata
from trid3nt.engines.telemac.modules import T2D
from trid3nt.engines.telemac.workflow import TelemacWorkflow
from trid3nt.inputs.input import Input
from trid3nt.inputs.slots import BED, DOMAIN
from trid3nt.runtime import register_workflow
from trid3nt.templates.telemac.rain_on_grid import rain_on_grid as current

class INPUTS:
    pour_point = Input()
    domain = Input(DOMAIN).find("hydrography", kind="basin", at="pour_point", span_km=15.0)
    bed = Input(BED).find("terrain")

class STEERING(T2D):
    DURATION = 3600.0

CAPTIONS = current.CAPTIONS
metadata = AtomicToolMetadata(name="telemac_rain_on_grid", engine="telemac",
                              source_class="workflow_dispatch", ttl_class="live-no-cache")
tool = register_workflow(TelemacWorkflow, metadata, sys.modules[__name__])
"""
    c = case(tmp_path)
    sha = c.lock.hold_template(source)
    c.lock.data.setdefault("called_templates", {})[name] = {
        "sha256": sha, "module": get(name).fn.workflow.template.__name__}
    c.lock.save()
    m = c.telemac_rain_on_grid()
    replayed = c._pinned(m._template)
    assert replayed.input("pour_point").type is Point
    assert replayed.input("domain").span_km == 15.0
    assert replayed.captions == {"FLUX": "outlet hydrograph"}
    assert m.DURATION == 3600.0
