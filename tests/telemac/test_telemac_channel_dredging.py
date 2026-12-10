"""The maintenance-dredge template as VALUES: the slots it stands on and the
plan the workflow builds from them.

Offline: nothing is fetched, meshed or solved. What is proved is the
DECLARATION - one domain row, one composed bed row, the reading the inflow
opens on, the two areas the template names no source for, the runtime levers it
no longer restates, and the two stages it still owns because this question
measures them on top of the domain.
"""

from __future__ import annotations

from seated import REACH, SEATED, row_inputs, template_tool, value_inputs
from trid3nt.engines.telemac.modules.gaia import GRADATION_PRESETS
from trid3nt.inputs.slots import BED, DISCHARGE, DOMAIN

_WORKFLOW = template_tool("telemac_channel_dredging").workflow
_STEERING = _WORKFLOW.template.STEERING

#: What the domain wave took off every template: the keyword twins the module's
#: dictionary already describes, the domain twins the slots replaced, and the
#: two levers the runtime declares once.
_DISSOLVED = {"location", "bbox", "river_geometry_uri",
              "friction_coefficient", "friction_law", "output_interval_min",
              "sim_duration_s", "time_origin", "grain_size_um",
              "bed_thickness_m", "bedload_formula", "morphological_factor"}


def _rows() -> dict:
    return {row.name: row for row in row_inputs(_WORKFLOW)}


def _recipe():
    from trid3nt.mesh.tool import recipe_from_plan_value

    return recipe_from_plan_value(_steps()["mesh"].kwargs["mesh"])


def test_the_domain_is_one_need_row_asked_at_the_seed_point():
    """The domain names the CLASS it needs and the point it is asked at; which
    fetcher answers - a reach walked downstream, a waterbody at a point - is the
    match's, ranked in the coverage order."""
    domain = _rows()["domain"]
    assert domain.slot is DOMAIN and domain.data_class == "hydrography"
    assert domain.coercion["near"] == "seed_point"
    assert domain.span_km == 2.0


def test_the_bed_is_one_need_row_the_stricter_class_the_match_composes():
    """The dredge asks the STRICTER class - the maintained prism, not the water
    around it - and the match's own bed rule composes it: the measurement where
    it measured, the terrain under the rest, never a producer or a merge stated
    on the template."""
    bed = _rows()["bed"]
    assert bed.slot is BED and bed.data_class == "channel survey"
    assert bed.producer is None
    assert [row.name for row in row_inputs(_WORKFLOW) if row.slot is BED] == ["bed"]


def test_the_flow_the_channel_is_dredged_under_is_a_need_row_not_a_record():
    """The inflow carries ONE number: a NEED row, and the
    user's own number wins over any record."""
    discharge = _rows()["discharge"]
    assert discharge.slot is DISCHARGE and discharge.data_class == "discharge series"
    assert discharge.producer is None


def test_the_bed_the_dredger_cuts_is_stated_as_the_module_s_own_keywords():
    """The class, the stock and the morphological factor are keywords GAIA
    carries, so the deck states them and a user overrides each by its own name;
    the composite carries only the gradation and the dredge. The transport law
    the deck wants IS the dictionary's own, so the deck states nothing."""
    slots = _STEERING.ASSERTED["coupling"][0]["slots"]
    assert slots["CLASSES_SEDIMENT_DIAMETERS"] == [2.0e-4]
    assert slots["LAYERS_INITIAL_THICKNESS"] == [5.0]
    assert "BED_LOAD_TRANSPORT_FORMULA_FOR_ALL_SANDS" not in slots
    assert slots["MORPHOLOGICAL_FACTOR"] == 10.0
    assert slots["MASS_BALANCE"] is True
    assert slots["bed"] == {"gradation": None, "presets": GRADATION_PRESETS}


def test_the_seated_inputs_are_carried_and_no_baseline_param_is_restated():
    declared = [prm.name for prm in value_inputs(_WORKFLOW)]
    # Every seated input is on the sheet; the ones this question does not state for
    # itself are seated at the end, in the order the engine seats them, and
    # one it differs on keeps its own place and its own opinion of the value.

    assert set(SEATED) <= set(declared)
    assert declared[-len(SEATED) - 1:] == [*SEATED, REACH]
    assert _DISSOLVED.isdisjoint(declared)


def test_every_slot_a_user_can_fill_reaches_the_wire():
    """A fairway the port supplies supersedes the matched reach, a surveyed
    raster supersedes the matched bed and a stated flow supersedes the reading,
    so all name a class or a role though none names a producer; the two areas
    are supplied and the line names none either."""
    assert {row.name for row in row_inputs(_WORKFLOW) if row.fills_from_user} == {
        "domain", "banks", "line", "bed", "discharge", "level", "dredge_area",
        "dump_area", "mesh"}


def test_the_two_areas_name_no_source_and_take_polygons():
    rows = _rows()
    for name in ("dredge_area", "dump_area"):
        assert rows[name].producer is None and rows[name].geometry == "polygon"


def test_a_dredge_releases_nothing_so_it_prescribes_no_tracer():
    assert _STEERING.ASSERTED["boundaries"]["tracers"] == []


def test_the_two_measured_rows_carry_their_noun_on_the_journal():
    """The captions carry the sentence for the two DATA rows the run journal opens
    on, keyed by the row's own name."""
    captions = _WORKFLOW._outputs()[1]
    assert (captions["discharge"], captions["level"]) == ("a streamflow",
                                                          "a water level")


def test_the_dredged_and_dumped_volumes_are_published_as_a_note():
    reads, captions = _WORKFLOW._outputs()
    (closure,) = reads
    assert (closure.kind, closure.module, closure.publish) == (
        "mass_balance", "gaia", "note")
    assert "dredged and dumped volumes" in captions["mass_balance"]


def test_the_dredge_is_measured_where_the_dig_names_its_areas_and_the_bed_its_stock():
    """The measurement is read off the stated Dredging: the first dig's areas and grade depth,
    and the stock of the bed it works, never a literal of the template."""
    dredge = _WORKFLOW.template.dredge
    assert dredge.kind == "dredge"
    assert dredge.reads == {"areas": {"dredge_area": "dredge_area", "dump_area": "dump_area"},
                            "grade_depth_m": "design_depth_m"}
    assert dredge.asked == {"dug_area": "dredge_area", "stock_m": 5.0}


def test_the_lever_defaults_are_the_templates_values_not_the_engines():
    rows = {row.name: row for row in _WORKFLOW.inputs}
    assert (rows["design_depth_m"].default, rows["dredge_end_s"].default, rows["dig_rate_m_per_s"].default) == (3.0, 3000.0, 0.002)
    assert rows["seed_point"].stated_only
