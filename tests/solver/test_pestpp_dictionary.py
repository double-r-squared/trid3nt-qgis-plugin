"""PEST++'s control options as the engine's dictionary: read, stated by name, locked, refused.

The dictionary is extracted from the 5.2.27 manual's tables and the 5.2.27 binary's own records of
parse-only studies (tests/fixtures/pestpp/defaults); these tests hold the committed rows to those records.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from trid3nt.tools.search.describe_keywords.describe_keywords import describe_keywords
from trid3nt.workflows.pestpp.authoring.control import Observed, Parameter, write_control
from trid3nt.workflows.pestpp.errors import PestppError
from trid3nt.workflows.pestpp.modules import LOCKED, PESTPP
from trid3nt.workflows.pestpp.staging import interface_files
from trid3nt.workflows.runtime.module import SlotRefused, accept

_ROOT = Path(__file__).resolve().parents[2]
_RECORDS = _ROOT / "tests" / "fixtures" / "pestpp" / "defaults"


def _extractor():
    spec = importlib.util.spec_from_file_location("extract_pestpp_dictionary",
                                                  _ROOT / "scripts" / "extract_pestpp_dictionary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows() -> list[dict]:
    return json.loads((_ROOT / "trid3nt" / "workflows" / "pestpp" / "modules" / "module_input"
                       / "pestpp.json").read_text())["keywords"]


def _study(tmp_path: Path, **stated) -> str:
    write_control(tmp_path, name="pestpp.pst", parameters=[Parameter("k", 1.0, 0.1, 10.0, "k")],
                  observations=[Observed("o1", 2.0, "heads", 1.0, "cited")], templates=[("m.tpl", "m.in")],
                  instructions=[("m.ins", "m.out")], command="mf6", stated=stated)
    return (tmp_path / "pestpp.pst").read_text()


def test_describe_keywords_reads_an_option_with_the_default_the_binary_takes_unstated():
    entry = describe_keywords(module="pestpp", keyword="ies_num_reals")["entry"]
    assert entry["engine_default"] == 50
    assert entry["rubrique"] == ["pestpp-ies"]
    assert entry["source"].startswith("PEST++ 5.2.27 users manual: 9.4")


def test_where_the_binary_and_the_manual_differ_the_binary_s_value_is_the_default():
    row = next(r for r in _rows() if r["keyword"] == "ies_subset_size")
    assert (row["default"], row["manual_default"]) == (-10, 4)
    assert describe_keywords(module="pestpp", keyword="IES_SUBSET_SIZE")["entry"]["engine_default"] == -10


def test_every_default_is_the_value_the_binary_prints_for_it_unstated():
    tool = _extractor()
    printed = {**tool.printed((_RECORDS / "pestpp.rec").read_text()),
               **tool.controlled((_RECORDS / "control.rec").read_text())}
    back = tool.stated_back((_RECORDS / "names.pst").read_text())
    checked = 0
    for row in _rows():
        said = printed.get(row["keyword"])
        if said is None or (row["keyword"] in back and back[row["keyword"]].strip(",") != said.strip(",")):
            continue
        if row["keyword"] not in tool.controlled((_RECORDS / "control.rec").read_text()) \
                and row["keyword"] not in back:
            continue
        assert tool._same(row["default"], tool._typed(row["type"], said)), row["keyword"]
        checked += 1
    assert checked > 100


def test_no_row_is_a_name_the_binary_does_not_read():
    unread = _extractor().unread((_RECORDS / "names.rec").read_text())
    assert {"da_hostart_cycle", "glm_norm_form", "ies_mda_decl_fac", "mou_crossover_prob", "mou_mutation_prob",
            "mou_risk_obj", "opt_external_dec_var_groups", "opt_iter_toll"} <= unread
    assert not unread & {row["keyword"] for row in _rows()}


def test_noptmax_unstated_is_the_binary_s_zero_iterations():
    assert describe_keywords(module="pestpp", keyword="noptmax")["entry"]["engine_default"] == 0


def test_a_stated_option_reaches_the_control_file(tmp_path):
    text = _study(tmp_path, IES_NUM_REALS=20, ies_lambda_mults=[0.1, 1.0], ies_enforce_bounds=False)
    lines = text.split("* control data keyword\n", 1)[1].split("*", 1)[0].splitlines()
    assert {"ies_num_reals 20", "ies_lambda_mults 0.1,1.0", "ies_enforce_bounds false"} <= set(lines)
    assert interface_files(tmp_path, "pestpp.pst") == ([("m.tpl", "m.in")], [("m.ins", "m.out")])


def test_an_option_stated_by_name_is_held_to_its_row():
    assert accept(PESTPP, "ies_num_reals", 20)[:2] == ("IES_NUM_REALS", 20)
    with pytest.raises(SlotRefused, match="ies_num_reals is INTEGER"):
        accept(PESTPP, "ies_num_reals", "twenty")
    with pytest.raises(SlotRefused, match="phi_based"):
        accept(PESTPP, "ies_subset_how", "best")


@pytest.mark.parametrize("name", sorted(LOCKED))
def test_a_locked_option_refuses_naming_why(name, tmp_path):
    with pytest.raises(SlotRefused, match=f"{name} is the study's own to state: "):
        accept(PESTPP, name, PESTPP.MODULE_INPUT[name.upper()].engine_default)
    with pytest.raises(PestppError, match="the study's own to state") as refused:
        _study(tmp_path, **{name: PESTPP.MODULE_INPUT[name.upper()].engine_default})
    assert refused.value.error_code == "PESTPP_OPTION_LOCKED"


def test_every_locked_option_is_a_row_of_the_dictionary():
    assert {name.upper() for name in LOCKED} <= set(PESTPP.MODULE_INPUT)


def test_an_unknown_name_refuses_in_one_line(tmp_path):
    with pytest.raises(SlotRefused) as refused:
        accept(PESTPP, "ies_num_realz", 2)
    assert str(refused.value) == "pestpp has no keyword 'ies_num_realz'."
    with pytest.raises(PestppError, match="pestpp has no option 'ies_num_realz'"):
        _study(tmp_path, ies_num_realz=2)


_CONTROL = {"relparmax", "facparmax", "facorig", "phiredswh", "noptswitch", "splitswh", "noptmax", "phiredstp",
            "nphistp", "nphinored", "relparstp", "nrelpar"}
_GROUP = {"inctyp", "derinc", "derinclb", "forcen", "derincmul", "dermthd"}


def _section(name: str) -> dict[str, dict]:
    return {row["keyword"]: row for row in _rows() if row["rubrique"] == [name]}


def test_the_control_data_variables_the_binary_reads_are_rows_with_the_default_it_prints():
    tool = _extractor()
    rows = _section("control data")
    assert set(rows) == _CONTROL
    printed = tool.controlled((_RECORDS / "control.rec").read_text())
    assert set(printed) <= set(rows)
    for name, said in printed.items():
        assert tool._same(rows[name]["default"], tool._typed(rows[name]["type"], said)), name
    assert [rows[name].get("default") for name in ("noptswitch", "splitswh")] == [None, None]
    assert not _CONTROL & tool.unread((_RECORDS / "names.rec").read_text())


def test_the_step_limits_default_to_the_values_the_binary_prints_not_ten():
    entry = describe_keywords(module="pestpp", keyword="facparmax")["entry"]
    assert (entry["engine_default"], entry["rubrique"]) == (1.1, ["control data"])
    assert describe_keywords(module="pestpp", keyword="relparmax")["entry"]["engine_default"] == 1.0
    assert describe_keywords(module="pestpp", keyword="phiredswh")["entry"]["engine_default"] == 0.1
    assert accept(PESTPP, "facparmax", 3.0)[:2] == ("FACPARMAX", 3.0)


def test_the_group_and_parameter_variables_the_binary_echoes_are_rows():
    tool = _extractor()
    groups, columns = _section("parameter groups"), _section("parameter data")
    assert set(groups) == _GROUP and set(columns) == {"partrans", "parchglim"}
    default = tool.grouped((_RECORDS / "control.rec").read_text())
    for name, said in default.items():
        assert tool._same(groups[name]["default"], tool._typed(groups[name]["type"], said)), name
    assert [name for name in _GROUP if "default" not in groups[name]] == ["dermthd"]
    assert not any("default" in row for row in columns.values())
    stated = tool.grouped((_RECORDS / "groups.rec").read_text())
    assert stated == {"inctyp": "absolute", "derinc": "0.05", "derinclb": "0.3", "forcen": "always_3",
                      "derincmul": "1.5"}
    assert (_RECORDS / "groups_grp.csv").read_text().splitlines()[0] == "pargpnme," + ",".join(
        ("inctyp", "derinc", "derinclb", "forcen", "derincmul", "dermthd"))
    assert "p1           none                  RELATIVE" in (_RECORDS / "groups.rec").read_text()


def _tables(tmp_path: Path, **stated) -> tuple[str, list[str], list[str]]:
    text = _study(tmp_path, **stated)
    read = lambda name: (tmp_path / name).read_text().splitlines()
    groups = read("study_groups.csv") if (tmp_path / "study_groups.csv").exists() else []
    return text, groups, read("study_parameters.csv")


def test_a_group_variable_stated_by_name_writes_the_group_table_with_the_dictionary_default_beside_it(tmp_path):
    text, groups, parameters = _tables(tmp_path, derinc=0.05, FORCEN="always_3")
    assert groups == ["pargpnme,inctyp,derinc,derinclb,forcen,derincmul,dermthd",
                      "k,relative,0.05,0.0,always_3,2.0,parabolic"]
    assert "* parameter groups external\nstudy_groups.csv\n* parameter data external" in text
    assert "derinc" not in text.split("* parameter groups external")[0]
    assert parameters[1].startswith("k,log,factor,")


def test_an_unstated_group_variable_leaves_the_binary_to_its_own_group(tmp_path):
    text, groups, _ = _tables(tmp_path, facparmax=3.0)
    assert groups == [] and "parameter groups" not in text
    assert "facparmax 3.0" in text.split("* control data keyword\n", 1)[1].splitlines()


def test_a_parameter_column_stated_by_name_replaces_it_for_every_parameter(tmp_path):
    _, _, parameters = _tables(tmp_path, partrans="none", parchglim="relative")
    assert parameters[1].startswith("k,none,relative,")
    with pytest.raises(SlotRefused, match="partrans"):
        accept(PESTPP, "partrans", "fixed")


def test_a_log_parameter_stated_a_relative_change_limit_refuses(tmp_path):
    with pytest.raises(PestppError, match="log-transformed") as refused:
        _study(tmp_path, parchglim="relative")
    assert refused.value.error_code == "PESTPP_OPTION_CONFLICT"


_DA_READ = ["da_num_reals", "da_use_mda", "da_parameter_cycle_table", "da_noptmax_schedule", "da_verbose_level",
            "da_lambda_mults", "da_localizer", "da_hotstart_cycle", "da_observation_ensemble",
            "da_parameter_ensemble", "da_restart_observation_ensemble", "da_subset_how", "da_drop_conflicts",
            "da_autoadaloc"]


def test_every_da_and_mou_option_the_binary_reads_is_a_row_from_its_own_record():
    held = {row["keyword"]: row for row in _rows()}
    for name in _DA_READ + ["mou_risk_objective", "mou_ppd_beta"]:
        assert name in held, name
        tool = name.split("_", 1)[0]
        assert held[name]["rubrique"] == [f"pestpp-{tool}"]
        assert f"defaults/{tool}/pestpp.rec" in held[name]["source"]
    assert held["da_hotstart_cycle"]["default"] == 0
    assert held["da_num_reals"]["default"] == held["ies_num_reals"]["default"] == 50
    assert held["da_lambda_mults"]["type"] == "ARRAY"


def test_a_name_the_tool_warns_it_does_not_read_is_no_row():
    tool = _extractor()
    held = {row["keyword"] for row in _rows()}
    for name in ("da", "mou"):
        record = (_RECORDS / name / "names.rec").read_text()
        assert not tool.unread(record) & held
    assert {"mou_crossover_prob", "mou_mutation_prob"} <= tool.unread((_RECORDS / "mou" / "names.rec").read_text())
    assert not held & {"da_scale_fac", "da_prior", "da_cov_aad", "mou_crossover_prob", "mou_mutation_prob"}


def test_a_record_row_default_is_the_value_its_tool_prints_unstated():
    tool = _extractor()
    checked = 0
    for row in _rows():
        if "/defaults/" not in row["source"] and "defaults/" not in row["source"]:
            continue
        name = row["source"].split("defaults/")[1].split("/")[0]
        echoes = tool.printed((_RECORDS / name / "pestpp.rec").read_text())
        echoed = row["source"].rsplit("echoes as ", 1)[-1] if "echoes as" in row["source"] else row["keyword"]
        if row.get("default") is not None:
            assert tool._same(row["default"], tool._typed(row["type"], echoes[echoed])), row["keyword"]
            checked += 1
    assert checked > 30


def test_a_printed_integer_option_the_manual_does_not_call_an_integer_is_real():
    tool = _extractor()
    assert tool._from_printed("1") == "REAL"
    assert tool._from_printed("-999") == "REAL"
    rows = {row["keyword"]: row for row in _rows()}
    assert rows["mou_pso_alpha"]["type"] == "REAL"
    assert rows["mou_risk_objective"]["type"] == "REAL"
    assert rows["max_run_fail"]["type"] == "INTEGER"
    assert rows["panther_poll_interval"]["type"] == "INTEGER"


def test_a_real_option_accepts_a_fractional_value():
    assert accept(PESTPP, "mou_pso_alpha", 0.5)[:2] == ("MOU_PSO_ALPHA", 0.5)
    with pytest.raises(SlotRefused, match="mou_pso_alpha is REAL"):
        accept(PESTPP, "mou_pso_alpha", "fast")


def test_a_printed_value_never_holds_another_options_name():
    tool = _extractor()
    record = (_RECORDS / "pestpp.rec").read_text()
    printed = tool.printed(record)
    assert "ies_run_realname" not in printed
    assert all(not tool._NAME_IN_VALUE.search(value) for value in printed.values())


def test_the_realname_options_carry_no_default_the_record_does_not_state():
    rows = {row["keyword"]: row for row in _rows()}
    for name in ("ies_run_realname", "da_run_realname"):
        assert "default" not in rows[name], name
    for row in _rows():
        assert "default" not in row or not isinstance(row["default"], str) or ":" not in row["default"], row["keyword"]
