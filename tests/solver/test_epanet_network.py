"""The EPANET network authoring: the ``.inp`` keyword read, the keyword override, and the staged check.

The network is a four-node verification fixture written for these tests; no run solves it."""

from __future__ import annotations

from pathlib import Path

import pytest

from trid3nt.workflows.epanet.authoring import native
from trid3nt.workflows.epanet.authoring.staged_check import check_staged_run
from trid3nt.workflows.epanet.errors import EpanetError

NETWORK = (Path(__file__).resolve().parents[1] / "fixtures" / "epanet" / "verification.inp").read_text()


def _stage(tmp_path: Path, text: str = NETWORK) -> Path:
    (tmp_path / "run.inp").write_text(text)
    return tmp_path


def _refused(tmp_path: Path, text: str, **kwargs) -> str:
    with pytest.raises(EpanetError) as refusal:
        check_staged_run(_stage(tmp_path, text), steering="run.inp", **kwargs)
    return refusal.value.error_code


def test_the_file_states_the_keywords_it_holds_and_nothing_else():
    assert native.held(NETWORK) == {
        "OPTIONS_UNITS": "GPM", "OPTIONS_HEADLOSS": "H-W",
        "TIMES_DURATION": "24:00", "TIMES_HYDRAULIC_TIMESTEP": "1:00"}


def test_an_override_round_trips_through_wntr_and_leaves_every_other_line(tmp_path):
    stated = {"TIMES_DURATION": "48:00", "OPTIONS_DEMAND_MODEL": "PDA", "REPORT_STATUS": "YES",
              "ENERGY_GLOBAL_PRICE": 0.1}
    text = native.override(NETWORK, stated)
    path = tmp_path / "overridden.inp"
    path.write_text(text)
    network = native.read_network(path)
    assert network.options.time.duration == 48 * 3600
    assert network.options.hydraulic.demand_model == "PDA"
    assert network.options.time.hydraulic_timestep == 3600
    assert network.options.report.status == "YES"
    assert network.options.energy.global_price == pytest.approx(0.1 / 3.6e6)  # WNTR holds energy per joule
    kept = [line for line in NETWORK.splitlines() if not line.startswith("Duration")]
    assert all(line in text.splitlines() for line in kept)
    assert native.held(text)["TIMES_DURATION"] == "48:00"


def test_an_override_replaces_a_keyword_the_file_states_once(tmp_path):
    text = native.override(NETWORK, {"OPTIONS_UNITS": "LPS"})
    assert text.count("UNITS") == 1 and "Units" not in text
    assert native.held(text)["OPTIONS_UNITS"] == "LPS"


def test_a_whole_number_override_is_spelled_as_one(tmp_path):
    assert "TRIALS 40\n" in native.override(NETWORK, {"OPTIONS_TRIALS": 40.0})


def test_an_override_names_the_keyword_the_dictionary_lacks():
    with pytest.raises(EpanetError) as refusal:
        native.override(NETWORK, {"OPTIONS_NOT_A_KEYWORD": 1})
    assert refusal.value.error_code == "EPANET_KEYWORD_UNKNOWN"


def test_a_network_that_stands_checks_clean(tmp_path):
    read = check_staged_run(_stage(tmp_path), steering="run.inp")
    assert read == {"nodes": 3, "links": 2, "wntr_nodes": 3, "wntr_links": 2}


def test_a_network_with_no_fixed_grade_node_refuses(tmp_path):
    text = NETWORK.replace("[RESERVOIRS]\nR1   50\n", "").replace("R1     J1", "J2     J1")
    assert _refused(tmp_path, text) == "EPANET_NO_FIXED_GRADE_NODE"


def test_a_link_to_a_node_the_file_never_states_refuses(tmp_path):
    assert _refused(tmp_path, NETWORK.replace("P2   J1     J2", "P2   J1     J9")) == "EPANET_LINK_ENDPOINT_MISSING"


def test_a_node_id_stated_twice_refuses(tmp_path):
    assert _refused(tmp_path, NETWORK.replace("J2   12    0.5", "J1   12    0.5")) == "EPANET_DUPLICATE_ID"


def test_a_pattern_the_file_never_states_refuses(tmp_path):
    assert _refused(tmp_path, NETWORK.replace("J1   10    1.0     P1", "J1   10    1.0     P9")) == "EPANET_REFERENCE_UNRESOLVED"


def test_a_control_on_a_link_the_file_never_states_refuses(tmp_path):
    text = NETWORK.replace("[PATTERNS]", "[CONTROLS]\nLINK P7 CLOSED AT TIME 5\n\n[PATTERNS]")
    assert _refused(tmp_path, text) == "EPANET_REFERENCE_UNRESOLVED"


def test_a_leakage_section_refuses_on_the_pinned_2_2_engine(tmp_path):
    assert _refused(tmp_path, NETWORK.replace("[END]", "[LEAKAGE]\nP1 0.1 0.2\n\n[END]")) == "EPANET_LEAKAGE_UNSUPPORTED"


def test_a_hydraulics_file_the_run_does_not_stage_refuses(tmp_path):
    text = NETWORK.replace("Headloss   H-W", "Headloss   H-W\nHydraulics USE saved.hyd")
    assert _refused(tmp_path, text) == "EPANET_HYDRAULICS_FILE_UNSTAGED"


def test_an_unrecognized_flow_unit_refuses(tmp_path):
    assert _refused(tmp_path, NETWORK.replace("Units      GPM", "Units      FURLONGS")) == "EPANET_UNITS_UNRECOGNIZED"


def test_a_map_with_no_stated_coordinate_system_refuses(tmp_path):
    assert _refused(tmp_path, NETWORK, georeferenced=True) == "EPANET_NETWORK_CRS_UNSTATED"


def test_a_run_that_places_no_map_needs_no_coordinate_system(tmp_path):
    assert check_staged_run(_stage(tmp_path), steering="run.inp")["nodes"] == 3


def test_a_stated_coordinate_system_needs_a_coordinate_for_every_node(tmp_path):
    assert _refused(tmp_path, NETWORK.replace("J2   20   0\n", ""), epsg=2926) == "EPANET_COORDINATES_MISSING"
    assert check_staged_run(_stage(tmp_path), steering="run.inp", epsg=2926)["nodes"] == 3


def test_degrees_in_the_backdrop_state_longitude_and_latitude(tmp_path):
    degrees = NETWORK.replace("[END]", "[BACKDROP]\nUNITS DEGREES\n\n[END]")
    assert check_staged_run(_stage(tmp_path, degrees), steering="run.inp", georeferenced=True)["nodes"] == 3
    assert _refused(tmp_path, degrees, epsg=2926) == "EPANET_NETWORK_CRS_CONFLICT"
    projected = degrees.replace("J2   20   0", "J2   2000000   0")
    assert _refused(tmp_path, projected, georeferenced=True) == "EPANET_COORDINATES_OUT_OF_RANGE"


def test_a_file_wntr_cannot_read_refuses_by_its_own_code(tmp_path):
    text = NETWORK.replace("P1   R1     J1     1000    12", "P1   R1     J1     1000    twelve")
    assert _refused(tmp_path, text) == "EPANET_INPUT_UNREAD"
