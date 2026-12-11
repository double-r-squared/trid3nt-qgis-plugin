"""Offline unit tests for the oil-spill engine template under the domain wave.

No solver / no network: the three engine-neutral slots it declares, the bed it
composes out of a survey and a terrain surface, the stages the workflow owns on
its behalf, the params it no longer restates, and the keyword opinions it moved
into the deck. Live end-to-end is the canary, whose packet is the evidence.
"""

from __future__ import annotations

import pytest

from trid3nt.inputs.slots import BED, DISCHARGE, DOMAIN
from seated import REACH, SEATED
from trid3nt.engines.telemac.modules import T2D
from trid3nt.engines.telemac.workflow import stated
from seated import template_tool

_WORKFLOW = template_tool("telemac_oil_spill").workflow
template = _WORKFLOW.template
from seated import value_inputs, row_inputs

_TOOL = "telemac_oil_spill"


def _workflow():
    return _WORKFLOW


def _rows():
    return {row.name: row for row in row_inputs(_workflow())}


def test_registered_on_the_model_surface():
    """The oil front is LIVE, and it is a template of the telemac engine."""
    import trid3nt_server.main as _main

    _main._import_tools_registry()
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    assert _TOOL in TEMPLATE_ENTRIES

    md = _workflow().metadata
    assert md.engine == "telemac"
    assert md.tier == "template"


def test_the_domain_is_the_class_it_needs_and_a_supplied_polygon_still_wins():
    """A river question needs a water body; which source cuts one here is the
    match's. The row carries a role, so it reaches the wire as an argument."""
    domain = _rows()["domain"]
    assert domain.slot == DOMAIN
    assert domain.producer is None
    assert domain.data_class == "hydrography"
    # The seed is the release POINT; a place name is geocoded before the call.
    assert domain.coercion["near"] == "release"
    assert domain.fills_from_user


def test_the_bed_is_one_row_stating_the_class_it_needs():
    """ONE bed row, stating bathymetry - the measurement where it measured, the
    terrain under the rest, which is the RUNTIME's rule and not a question's."""
    rows = _rows()
    assert [name for name, row in rows.items() if row.slot == BED] == ["bed"]
    bed = rows["bed"]
    assert bed.producer is None
    assert bed.data_class == "bathymetry"


def test_the_level_is_matched_the_same_way_the_discharge_is():
    """The water level is the same kind of row as the discharge: one class the
    match ranks, no producer stated on the template."""
    level = _rows()["level"]
    assert level.producer is None
    assert level.data_class == "water level series"


def test_the_discharge_is_one_reading_and_never_the_grid_it_came_from():
    """The step that opens the channel takes an ingested Observation: which site
    reports the flow and how old the sample is are the slot's to decide."""
    discharge = _rows()["discharge"]
    assert discharge.slot == DISCHARGE
    assert discharge.producer is None
    assert discharge.data_class == "discharge series"
    assert discharge.coercion["near"] is None
    assert "to_units" not in discharge.coercion


def test_the_baseline_params_are_the_runtimes_and_are_not_restated():
    """A template declares no domain twin, no keyword twin and no seated input of its
    own; the mesh ask's, the engine's and the bed's are seated on it."""
    declared = [prm.name for prm in value_inputs(_workflow())]
    for gone in ("location", "bbox", "river_geometry_uri",
                 "friction_law", "friction_coefficient", "output_interval_min",
                 "evaporation_mm_per_day", "rainfall_gridmet_window",
                 "sim_duration_s", "n_drogues", "drogues_period_s",
                 "wind_speed_mps", "wind_direction_deg", "rainfall_mm_per_day"):
        assert gone not in declared, gone
    assert set(SEATED) <= set(declared)
    # Every seated input is on the sheet; the ones this question does not state for
    # itself are seated at the end, in the order the engine seats them, and
    # one it differs on keeps its own place and its own opinion of the value.
    own = [prm.name for prm in value_inputs(_WORKFLOW) if prm.name not in (*SEATED, REACH)]
    assert declared[:len(own)] == own
    seated = [name for name in SEATED if name not in own] + [REACH]
    assert declared[len(own):] == seated


def test_the_question_keeps_only_its_own_inputs():
    """What an oil question asks: where the oil went in, which oil, how much
    dissolved and how the slick is drawn. The flow that carries it is the inflow
    run's value, which is the discharge ROW's, so it is no param of this one."""
    declared = {prm.name for prm in value_inputs(_workflow())}
    assert "discharge_m3s" not in declared
    assert {"release", "spill_duration_s", "oil_type",
            "oil_release_step"} <= declared
    # the source strength and its dissolved concentration are the deck's own
    # fixed keyword values now, not a lever this question states.
    assert not declared & {"source_q_m3s", "oil_concentration_mgl"}


def test_the_source_is_stated_as_the_four_source_keywords_by_name():
    """No ``releases`` composite: the deck states WHERE, HOW MUCH and AT WHAT
    CONCENTRATION as the engine's own keywords, one element per source."""
    asserted = template.STEERING.ASSERTED
    assert "ABSCISSAE_OF_SOURCES" not in asserted
    assert "ORDINATES_OF_SOURCES" not in asserted
    assert asserted["WATER_DISCHARGE_OF_SOURCES"] == [8.0]
    assert asserted["VALUES_OF_THE_TRACERS_AT_THE_SOURCES"] == [100.0]
    assert "releases" not in asserted


def test_the_sources_composite_writes_only_the_sources_file():
    """``Sources(window_s=)`` reads the discharge and the tracer value
    off the sheet by the keywords stated above, and writes the SOURCES FILE."""
    from trid3nt.engines.telemac.modules.telemac2d import SOURCES_FILENAME

    slots, files = T2D.COMPOSITES["sources"].expand(
        {"window_s": 300.0, "settled": {"until_s": 3600.0},
         "q": [8.0], "tracers": [100.0]})
    assert slots == {"SOURCES_FILE": SOURCES_FILENAME}
    assert list(files) == [SOURCES_FILENAME]


def test_the_spill_window_is_the_questions_own_input_and_stays_a_param():
    asserted = template.STEERING.ASSERTED
    assert asserted["sources"]["window_s"] == "spill_duration_s"


def test_the_ex_release_params_are_gone_from_the_declared_wire():
    """The discharge and its dissolved concentration were only ever a twin
    inside the release composite; they leave with it, off both the declared
    params and the wire the model is offered - a caller naming the old name
    gets no such slot."""
    import inspect

    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    declared = {p.name for p in value_inputs(_workflow())}
    wire = set(inspect.signature(TEMPLATE_ENTRIES[_TOOL].fn).parameters)
    gone = {"source_q_m3s", "oil_concentration_mgl"}
    assert not (declared & gone) and not (wire & gone)


def test_a_calm_dry_deck_writes_no_wind_and_no_rain_at_all():
    """A calm, dry deck states no wind and no rain keyword at all: a user who
    wants either sets the keyword by its own name."""
    asserted = set(template.STEERING.ASSERTED)
    assert not {"WIND", "SPEED_AND_DIRECTION_OF_WIND", "RAIN_OR_EVAPORATION",
                 "RAIN_OR_EVAPORATION_IN_MM_PER_DAY"} & asserted


def test_the_slots_reach_the_wire_as_arguments():
    """A drawn harbour, a supplied polygon and a surveyed bed all arrive the same
    way: the roles are on the generated signature."""
    import inspect

    signature = inspect.signature(template_tool(_TOOL))
    assert "domain" in signature.parameters
    assert "bed" in signature.parameters
    assert "location" not in signature.parameters


@pytest.mark.parametrize("name", ["T1", "drogues"])
def test_every_published_read_carries_its_caption(name):
    """CAPTIONS covers every read this template PLACES; the rows keyed beside
    them are the sentences the journal opens a measured slot with."""
    assert name in template.CAPTIONS
    assert {p.variable or p.kind for p in template.OUTPUTS} <= set(
        template.CAPTIONS)
