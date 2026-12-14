"""The two facts a run is recorded under: the ENGINE, and the MODULE of it that ran.

A question-named solver made every run of the family answer to one sibling's
name; one registration per engine plus the manifest's own ``case.module`` is what
replaced it. The provenance vocabulary is pinned here for the same reason: a
closed set is only closed if something reads it down. Offline - no solver."""

from __future__ import annotations

import pytest

from trid3nt_contracts.common import Origin

#: Every registered TELEMAC template, and the module its steering body fills.
TEMPLATE_MODULES: tuple[tuple[str, str], ...] = (
    ("telemac_dye_release", "telemac2d"),
    ("telemac_oil_spill", "telemac2d"),
    ("telemac_bed_scour", "telemac2d"),
    ("telemac_sediment_plume", "telemac2d"),
    ("telemac_do_sag", "telemac2d"),
    ("telemac_water_temperature", "telemac2d"),
    ("telemac_micropollutant_release", "telemac2d"),
    ("telemac_eutrophication", "telemac2d"),
    ("telemac_ice_cover", "telemac2d"),
    ("telemac_rain_on_grid", "telemac2d"),
    ("telemac3d_stratified_flow", "telemac3d"),
    ("artemis_harbor_agitation", "artemis"),
)


def _steering(tool_name: str) -> type:
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    return TEMPLATE_ENTRIES[tool_name].fn.workflow.steering


@pytest.mark.parametrize("tool_name,module", TEMPLATE_MODULES)
def test_every_template_is_values_over_a_module_of_the_one_engine(tool_name, module):
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    workflow = TEMPLATE_ENTRIES[tool_name].fn.workflow
    assert workflow.engine == "telemac"
    assert _steering(tool_name).MODULE == module


def test_the_card_vocabulary_includes_study_application():
    assert sorted(origin.value for origin in Origin) == [
        "derived", "file", "producer", "study", "template", "user"]


@pytest.mark.parametrize("tool_name,_module", TEMPLATE_MODULES)
def test_every_slot_of_a_template_s_default_fill_carries_one_of_the_four(
        tool_name, _module):
    """The default fill is what the body states before a run measures anything:
    the values that stand, and the assertions still waiting on a read."""
    from trid3nt.runtime.sheet import _standing

    _body, standing, pending = _standing(_steering(tool_name))
    assert standing or pending, tool_name
    expected = {Origin.DERIVED, Origin.PRODUCER, Origin.TEMPLATE, Origin.USER}
    for name, row in standing.items():
        assert row.provenance.origin in expected, f"{tool_name}.{name}"
    for name, (_value, provenance) in pending.items():
        assert provenance.origin in expected, f"{tool_name}.{name}"


def test_the_run_record_carries_the_engine_and_the_module_and_the_template_it_is_handed():
    """A run is recorded under the engine and the module that ran it, and the template the
    publish stage names; a record built naming none carries none, and the template still
    survives as the provenance of the slots it filled."""
    from trid3nt.runtime import journal

    record = journal.build_record(
        run_id="RUN1", engine="telemac", module="telemac2d",
        inputs={"DURATION": {"value": 3600.0, "origin": "template",
                             "source": "telemac_dye_release"},
                "GEOMETRY FILE": {"value": "mesh.slf", "origin": "producer",
                                  "source": "mesh"}},
        result=None,
        wall_seconds=1.0, origin="session", notes=())
    assert record["engine"] == "telemac" and record["module"] == "telemac2d"
    assert record["template"] is None and record["model"] is None and record["version"] is None
    assert record["inputs"]["DURATION"] == {
        "value": 3600.0, "origin": "template", "source": "telemac_dye_release"}


def test_the_module_and_the_deck_are_read_off_the_solve_step_the_workflow_declares():
    from types import SimpleNamespace

    from trid3nt.engines.telemac.workflow import TelemacWorkflow

    run = SimpleNamespace(inputs={}, results={"solve": {
        "module": "artemis",
        "sheet": {"filled": {"DURATION": {"keyword": "DURATION", "value": 600.0,
                                          "provenance": "template: t"}}}}})
    assert TelemacWorkflow._module(TelemacWorkflow, run) == "artemis"
    declaring = SimpleNamespace(solve_step=TelemacWorkflow.solve_step, inputs=())
    assert TelemacWorkflow._inputs(declaring, run, {}) == {
        "DURATION": {"value": 600.0, "origin": "template", "source": "t"}}


@pytest.mark.parametrize("tool_name,_module", TEMPLATE_MODULES)
def test_a_template_s_own_name_is_what_its_slots_are_stamped_with(
        tool_name, _module):
    """The detail beside the ``template`` origin is the template, not the body
    class: eight templates share the class names, and a page that selects its own
    runs by the provenance needs the name that tells them apart."""
    from trid3nt.runtime.sheet import _standing

    _body, standing, pending = _standing(_steering(tool_name), tool_name)
    stamped = [row.provenance for row in standing.values()]
    stamped += [provenance for _value, provenance in pending.values()]
    for provenance in stamped:
        if provenance.origin is Origin.TEMPLATE:
            assert str(provenance) == f"template: {tool_name}"


