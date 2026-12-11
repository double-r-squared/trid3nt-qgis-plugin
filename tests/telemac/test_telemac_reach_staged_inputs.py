"""The reach's manifest is a CASE: an engine, a file, and what must come back.

The server authors the steering file against the accepted mesh and stages both, so
the manifest carries the ``case`` the worker dispatches on - which engine, which
steering file, which results are the success convention - plus the ``inputs`` the
launcher walks into the run directory. Pinned: that contract and its refusals."""

from __future__ import annotations

import json

import pytest

from trid3nt.solver.staging import (
    _write_manifest,
)


class _FakeS3:
    def __init__(self) -> None:
        self.put: dict | None = None

    def put_object(self, **kw):  # noqa: ANN001
        self.put = kw


_CASE = {"module": "telemac2d", "steering": "t2d_river.cas",
         "results": ["r2d_river.slf"],
         "server_facts": {"utm_epsg": 32610, "npoin": 812,
                          "bed_source": "3dep"}}

_SOLVE_INPUTS = [
    {"gs_uri": "s3://cache/mesh/M1/mesh.slf", "dest": "river.slf"},
    {"gs_uri": "s3://cache/mesh/M1/mesh.cli", "dest": "river.cli"},
    {"gs_uri": "s3://cache/telemac/RUNTAG/t2d_river.cas", "dest": "t2d_river.cas"},
]


def _stage(monkeypatch, case: dict, *, outputs: list[str] | None = None,
           inputs: list[dict[str, str]] | None = None) -> dict:
    from trid3nt.store import objects as storage

    fake = _FakeS3()
    monkeypatch.setattr(storage, "client", lambda: fake)
    monkeypatch.setattr("trid3nt.store.objects.cache_bucket", lambda: "test-cache")
    _write_manifest(case, "RUNTAG", outputs=outputs or ["r2d_river.slf"],
                    inputs=inputs or [], prefix="telemac")
    assert fake.put is not None
    return json.loads(fake.put["Body"])


def test_the_reach_manifest_names_the_case_the_worker_dispatches_on(monkeypatch):
    doc = _stage(monkeypatch, _CASE, inputs=_SOLVE_INPUTS)
    assert doc["case"] == _CASE
    assert "reach" not in doc
    assert [row["dest"] for row in doc["inputs"]] == [
        "river.slf", "river.cli", "t2d_river.cas"]


def test_an_unstaged_manifest_carries_an_empty_inputs_list(monkeypatch):
    """The key is always present: the worker's contract reads it unconditionally."""
    assert _stage(monkeypatch, _CASE)["inputs"] == []


def test_writing_the_manifest_requires_a_cache_bucket(monkeypatch):
    from trid3nt.store import objects as storage

    from trid3nt.solver.solver import SolverDispatchError

    monkeypatch.setattr(storage, "client", lambda: _FakeS3())
    with pytest.raises(SolverDispatchError) as caught:
        _write_manifest(_CASE, "RUNTAG", outputs=["r2d_river.slf"], inputs=[],
                        prefix="telemac")
    assert caught.value.error_code == "SOLVER_DISPATCH_FAILED"


def _results(name: str) -> tuple:
    """The files this template says its run has to write: its RESULTS where it lists them; a template over the
    engine's interface states the deck's own RESULTS file and the result files each body of the deck states."""
    from trid3nt.engines.telemac.modules import wrapper_for
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    template = TEMPLATE_ENTRIES[name].fn.workflow.template
    if not hasattr(template, "INTERFACE"):
        return tuple(getattr(template, "RESULTS", ()))
    steering = template.STEERING
    stated = steering.ASSERTED
    bodies = [(steering, stated), *((wrapper_for(body["module"]), body.get("slots") or {})
                                    for body in stated.get("coupling") or ())]
    return (stated[steering.RESULT_KEYWORD],
            *(body_stated[key] for body, body_stated in bodies for key in body.RESULT_FILES if body_stated.get(key)))


def test_a_plain_tracer_run_must_produce_its_result_and_its_restart():
    """Only an UNCOUPLED run drives the stepped arm, so only one is asked for
    the perfect-restart record a continuation reads."""
    assert _results("telemac_dye_release") == ("r2d_domain.slf",
                                                  "restart_domain.slf")


def test_sediment_must_produce_the_gaia_result_and_is_asked_for_no_restart():
    """A coupled class runs the module's own launcher whole."""
    for name in ("telemac_bed_scour", "telemac_sediment_plume"):
        assert _results(name) == ("r2d_domain.slf", "gaia_domain.slf"), name


def test_oil_must_produce_the_track_the_slick_is_read_from():
    """The slick and the particle snapshots are built on the SERVER off this
    track, so neither is a file the worker is asked to write."""
    from types import SimpleNamespace
    from trid3nt.engines.telemac.modules.telemac2d import T2D
    from trid3nt.engines.telemac.modules.sheet import TelemacSheet

    assert _results("telemac_oil_spill") == ("r2d_domain.slf", "restart_domain.slf")
    slot = T2D.MODULE_INPUT["ASCII_DROGUES_FILE"]
    sheet = TelemacSheet(body=T2D, filled={"ASCII_DROGUES_FILE": SimpleNamespace(slot=slot, value="drogues.txt")})
    assert sheet.kept() == ("drogues.txt",)


def test_a_waqtel_run_asks_only_for_the_carriers_own_result():
    """The Door restates no file the deck already names, so what a coupled run
    is asked for is the carrier result the steering body itself declares."""
    from seated import template_tool

    assert _results("telemac_do_sag") == ("r2d_domain.slf",)
    assert template_tool("telemac_do_sag").workflow.template.STEERING.ASSERTED["RESULTS_FILE"] == "r2d_domain.slf"


def test_no_reach_run_declares_a_bed_cog_output():
    """The node-lattice bed COG is dead; nothing may name it as a result."""
    for name in ("telemac_dye_release", "telemac_do_sag", "telemac_bed_scour",
                 "telemac_oil_spill", "telemac_sediment_plume"):
        assert "bed_bathymetry.tif" not in _results(name)


def test_the_case_section_names_the_engine_the_file_and_the_results():
    from trid3nt.solver.staging import case_section

    case = case_section(
        module="telemac2d", steering="t2d_river.cas",
        results=["r2d_river.slf", "full_listing.log"],
        server_facts={"utm_epsg": 32610, "npoin": 812, "bed_source": "3dep"})
    assert case["module"] == "telemac2d"
    assert case["steering"] == "t2d_river.cas"
    assert case["results"] == ["r2d_river.slf", "full_listing.log"]
    assert case["server_facts"]["utm_epsg"] == 32610
    # WHICH family a run belongs to is nobody's question here: the section
    # carried the word to the worker, the worker copied it into a report no
    # reader ever opened it from, and the solver name is what a run listing is
    # read by.
    assert "family" not in case
    # no user fortran was asked for, so the key is ABSENT rather than null: the
    # worker's strict gate reads a present key as a file it must compile.
    assert "user_fortran" not in case
    # EVERY deck of the run names its own: the host's and, on a coupled run,
    # the coupled module's, handed over as they stand.
    assert case_section(
        module="telemac2d", steering="t2d_river.cas", results=[],
        server_facts={}, user_fortran=["T2D_user_fortran", "Tom_user_fortran"]
    )["user_fortran"] == ["T2D_user_fortran", "Tom_user_fortran"]
    # the coupling reads the same way: an uncoupled case names none, and the
    # worker's runner choice turns on the word being there.
    assert "coupling" not in case
    assert case_section(module="telemac2d", steering="t2d_river.cas",
                        results=[], server_facts={},
                        coupling="waqtel")["coupling"] == "waqtel"


def test_a_continued_case_names_the_staged_file_it_restarts_from():
    """Absent on a fresh run, so a present key is always a real continuation."""
    from trid3nt.solver.staging import case_section

    fresh = case_section(module="telemac2d", steering="t2d_river.cas",
                         results=[], server_facts={})
    assert "continue_from" not in fresh
    assert case_section(module="telemac2d", steering="t2d_river.cas", results=[],
                        server_facts={},
                        continue_from="previous.slf")["continue_from"] == \
        "previous.slf"


def test_the_continuation_starts_where_the_restart_file_says_it_does(monkeypatch,
                                                                    tmp_path):
    """The instant is READ, never computed from the ask.

    The engine writes its restart at its own last time step, which is neither the
    graphic period nor the duration asked for, so a derived instant is the wrong clock."""
    import trid3nt.engines.telemac.modules.outputs as reader
    from trid3nt.engines.telemac.authoring.initial_state import (
        _continuation_state,
    )
    from trid3nt.engines.telemac.errors import TelemacError

    previous = tmp_path / "restart_river.slf"
    previous.write_bytes(b"selafin")
    monkeypatch.setattr(reader, "read_selafin", lambda path: {
        "times": [0.0, 104.2, 600.192], "npoin": 3,
        "varnames": ["WATER DEPTH", "FREE SURFACE"],
        "data": {"WATER DEPTH": [[1.0, 1.0, 1.0], [1.0, 0.5, 0.0],
                                 [0.7, 0.0, 0.0]],
                 "FREE SURFACE": [[9.0] * 3] * 3}})
    state = _continuation_state(str(previous), 3)
    assert state["start_s"] == 600.192
    # the state a release is settled against is the LAST frame's own wet/dry
    assert list(state["wet"]) == [True, False, False]

    monkeypatch.setattr(reader, "read_selafin", lambda path: {"times": [],
                                                               "npoin": 3})
    with pytest.raises(TelemacError) as exc:
        _continuation_state(str(previous), 3)
    assert exc.value.error_code == "TELEMAC_CONTINUATION_UNREADABLE"


def test_a_previous_computation_on_this_mesh_is_accepted_and_another_refused(
        monkeypatch, tmp_path):
    """The previous-computation slot accepts a result whose header counts this
    run's mesh nodes, and refuses by name, with both counts, any other."""
    import trid3nt.engines.telemac.modules.outputs as reader
    from trid3nt.engines.telemac.authoring.initial_state import (
        initial_state_of,
    )
    from trid3nt.engines.telemac.errors import TelemacError

    previous = tmp_path / "restart_river.slf"
    previous.write_bytes(b"selafin")
    monkeypatch.setattr(reader, "read_selafin", lambda path: {
        "times": [0.0, 60.0], "npoin": 4, "npoin2": 4,
        "varnames": ["WATER DEPTH"], "data": {"WATER DEPTH": [[1.0] * 4] * 2}})
    assert initial_state_of(str(previous), 4)["start_s"] == 60.0
    with pytest.raises(TelemacError, match="holds 4 nodes and this run's mesh 5"
                       ) as exc:
        initial_state_of(str(previous), 5)
    assert exc.value.error_code == "TELEMAC_CONTINUATION_REFUSED"


def test_the_case_names_the_module_the_DECK_says_it_couples_with():
    """WHICH runner can drive a coupled case is read off the deck's own COUPLING
    WITH rather than a second table beside it."""
    from trid3nt.engines.telemac.modules import T2D, WAQTEL, fill

    coupled = fill(T2D, produced={"substance": "sewage"}, coupling=[WAQTEL.degradation(
        substance="substance", presets={"sewage": {"law": 2, "coef": 0.173}})])
    assert dict(coupled.resolved())["COUPLING WITH"] == "WAQTEL"
    assert "COUPLING WITH" not in dict(fill(T2D, DURATION=600.0).resolved())


def test_the_one_writer_stages_every_front_under_its_own_prefix(monkeypatch):
    from trid3nt.store import objects as storage
    from trid3nt.solver.staging import stage_manifest

    fake = _FakeS3()
    monkeypatch.setattr(storage, "client", lambda: fake)
    monkeypatch.setattr("trid3nt.store.objects.cache_bucket", lambda: "test-cache")
    uri = stage_manifest(
        section="agitation", config={"name": "harbour"}, run_id="RUNTAG",
        outputs=["res.slf"], prefix="artemis")
    assert uri == "s3://test-cache/artemis/RUNTAG/manifest.json"
    doc = json.loads(fake.put["Body"])
    assert doc["agitation"] == {"name": "harbour"}
    assert doc["inputs"] == []


def test_a_fresh_run_opened_flat_is_wet_only_where_the_bed_stands_under_its_level():
    from trid3nt.engines.telemac.authoring.initial_state import initial_state_of

    state = initial_state_of(None, 3, bed=[289.33, 291.385, 292.28], level_m=291.385)
    assert list(state["wet"]) == [True, False, False]
    assert "291.385" in state["note"] and "1 of 3" in state["note"]
