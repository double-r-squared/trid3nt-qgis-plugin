"""The resolution-sensitivity label: which PUBLISHED reads a coarse mesh gets wrong.

The mechanism is skeleton-level: a template declares which of the quantities it
publishes sit in which measured class, and the run's own resolution lever decides
which sentence it gets. The DIRECTION tests drive the real resolver, because the
user/default distinction is a property of the rows it produces and a hand-built
row can assert a fiction.
"""

from __future__ import annotations

import asyncio

import pytest

from seated import resolve_params
from trid3nt.runtime.resolution import (
    CLASSES,
    SensitivityDecl,
    sensitivity_notes,
)


_DECL = SensitivityDecl((("water_depth", "extent"),
                         ("inundation_depth", "peak")),
                        lever="target_resolution_m")


def test_a_declaration_refuses_a_class_nobody_can_read() -> None:
    with pytest.raises(ValueError) as excinfo:
        SensitivityDecl((("dye_concentration", "vibes"),))
    assert "vibes" in str(excinfo.value)
    assert all(c in str(excinfo.value) for c in CLASSES)


#: A template whose resolution lever is optional on the USER door and whose
#: derivations are pure, so the rows under test are the real resolver's output
#: and no network is touched.
_TEMPLATE, _LEVER = "telemac_do_sag", "mesh_resolution_m"
_QUANTITY = "dissolved_oxygen"


def _inputs_of(workflow, supplied):
    """The run's inputs by name, as the fill's own verdicts state their origins."""
    answered = asyncio.run(resolve_params(workflow.inputs, supplied))
    return {name: {"value": verdict.value, "origin": verdict.origin.value}
            for name, verdict in answered.items() if verdict.origin}


def _resolved_rows(**supplied):
    """The REAL rows: what the fill answers for this template's values."""
    from trid3nt.entries import CATALOGS
    TEMPLATES = CATALOGS["template"]

    workflow = TEMPLATES[_TEMPLATE].fn.workflow
    return workflow, _inputs_of(workflow, supplied)


def test_a_default_spacing_run_is_labeled_a_bound() -> None:
    """The un-refined run is the case the evidence was measured on."""
    workflow, rows = _resolved_rows(location="Eel River near Scotia, California")

    assert _LEVER not in rows, (
        "nobody supplied an edge, so none is seated: the mesh takes the finest "
        "cell of the data it is built over")

    notes = sensitivity_notes(
        workflow.sensitivity, {_QUANTITY}, rows,
        mesh_size_m=250.0)
    assert len(notes) == 1, "one mesh is one fact, not one note per quantity"
    note = notes[0]
    assert note.startswith("RESOLUTION-LIMITED, TREAT AS A BOUND:")
    assert _QUANTITY in note
    assert "250 m" in note
    assert _LEVER in note, "the note names the lever to turn"
    assert "unsafe direction" in note


def test_a_refined_run_says_refined_is_not_converged() -> None:
    workflow, rows = _resolved_rows(location="Eel River near Scotia, California",
                                    **{_LEVER: 25.0})

    assert rows[_LEVER] == {"value": 25.0, "origin": "user"}

    notes = sensitivity_notes(
        workflow.sensitivity, {_QUANTITY}, rows,
        mesh_size_m=25.0)
    assert len(notes) == 1
    assert notes[0].startswith("RESOLUTION-SENSITIVE:")
    assert "not a demonstrated convergence" in notes[0]
    assert "25 m" in notes[0]


def test_a_granularity_stated_as_a_keyword_is_read_off_the_one_map() -> None:
    """A lever the module carries as a KEYWORD is read where a value's is - the
    run's inputs by name: a run whose plane count the user stated is refined,
    and one left at the deck's own is a bound."""
    from trid3nt.entries import CATALOGS
    TEMPLATES = CATALOGS["template"]

    workflow = TEMPLATES["telemac3d_stratified_flow"].fn.workflow
    lever = workflow.sensitivity.lever
    assert lever == "NUMBER_OF_HORIZONTAL_LEVELS"
    published = {"water_temperature"}
    rows = _inputs_of(workflow, {})

    bound = sensitivity_notes(workflow.sensitivity, published, {
        **rows, lever: {"value": 6, "origin": "template", "source": "STEERING"}})
    assert bound[0].startswith("RESOLUTION-LIMITED, TREAT AS A BOUND:")
    refined = sensitivity_notes(workflow.sensitivity, published, {
        **rows, lever: {"value": 12, "origin": "user", "source": None}})
    assert refined[0].startswith("RESOLUTION-SENSITIVE:")


def test_a_quantity_the_run_did_not_publish_is_not_labeled() -> None:
    """A note about a product that is not there points at nothing."""
    notes = sensitivity_notes(
        _DECL, {"water_depth"},
        {"target_resolution_m": {"origin": "derived"}}, mesh_size_m=250.0)
    assert "inundation_depth" not in notes[0]
    assert "water_depth" in notes[0]


def test_no_declaration_and_nothing_published_are_both_no_note() -> None:
    assert sensitivity_notes(SensitivityDecl(), {"water_depth"}, {}) == ()
    assert sensitivity_notes(_DECL, set(), {}) == ()


@pytest.mark.parametrize("template,quantity,cls", [
    ("telemac_do_sag", "dissolved_oxygen", "location"),
    ("telemac_dye_release", "dye_concentration", "peak"),
    ("artemis_harbor_agitation", "agitation_coefficient", "peak"),
    ("telemac3d_stratified_flow", "water_temperature", "gradient"),
])
def test_every_telemac_template_declares_its_sensitive_reads(
        template: str, quantity: str, cls: str) -> None:
    """The three named templates plus the rest of the family, from one evidence set."""
    from trid3nt.entries import CATALOGS
    TEMPLATES = CATALOGS["template"]

    workflow = TEMPLATES[template].fn.workflow
    assert (quantity, cls) in workflow.sensitivity.rows
    # a converged class must NOT be labeled: labeling everything is labeling nothing
    for converged in ("bottom", "free_surface", "sheltering_ratio"):
        assert converged not in dict(workflow.sensitivity.rows)


def test_every_declared_quantity_is_one_a_template_publishes() -> None:
    """A declaration names what the RUN publishes, so every row has to be a
    caption this template gives one of its own reads or a variable its module
    writes - never a field of its own."""
    from trid3nt.render.formats import quantity_of
    from trid3nt.entries import CATALOGS
    TEMPLATES = CATALOGS["template"]
    from trid3nt.engines.telemac.modules import wrapper_for

    for entry in TEMPLATES.values():
        workflow = getattr(getattr(entry, "fn", None), "workflow", None)
        if workflow is None or not workflow.sensitivity:
            continue
        captioned = {quantity_of(caption)
                     for caption in workflow.captions.values()}
        written = {quantity_of(row.name)
                   for module in ("telemac2d", "telemac3d", "gaia", "khione",
                                  "tomawac", "waqtel", "artemis")
                   for row in wrapper_for(module).MODULE_OUTPUT.values()}
        for quantity, _cls in workflow.sensitivity.rows:
            assert quantity in captioned | written, (
                f"{workflow.name} declares {quantity!r}, which is neither a "
                "caption it gives a read nor a variable a module writes")


def test_the_spacing_is_read_off_the_mesh_the_run_published() -> None:
    """The edge is a fact of the SOLVE, so the note reads the solve step's own
    record rather than a field on the layer."""
    from trid3nt.runtime.workflow import RunResult
    from trid3nt.entries import CATALOGS
    TEMPLATES = CATALOGS["template"]

    workflow = TEMPLATES[_TEMPLATE].fn.workflow
    run = RunResult(value=None)
    run.results[workflow.solve_step] = {"mesh_size_m": 62.5}
    assert workflow._mesh_size_m(run) == 62.5


def test_the_published_set_is_the_run_s_own_layers() -> None:
    """What a run published is read off its own record."""
    from trid3nt.runtime.workflow import RunResult
    from trid3nt.entries import CATALOGS
    TEMPLATES = CATALOGS["template"]

    workflow = TEMPLATES[_TEMPLATE].fn.workflow
    run = RunResult(value=None)
    run.outputs.append({"quantity": "water_depth"})
    run.outputs.append({"quantity": None})
    assert workflow._published(run) == {"water_depth"}
