"""The case folders are the only list of cases: made, listed, found, retitled, pinned to an area, deleted and
exported through the SDK, each by its own function, the id and title recorded in ``case.json``."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

from trid3nt import case
from trid3nt.errors import DeclarationError
from trid3nt.workspace import cases
from trid3nt.workspace.runner import Lease


def _root() -> Path:
    return Path(os.environ["TRID3NT_HOME"]) / "cases"


def test_a_created_case_is_a_folder_named_by_its_title_with_its_id_inside():
    made = cases.create_case("Flood: Tampa/Bay", bbox=(-82.9, 27.5, -82.3, 28.1))

    folder = cases.find_case(made.case_id)
    assert folder.parent == _root() and folder.name == "Flood- Tampa-Bay"
    assert json.loads((folder / "case.json").read_text(encoding="utf-8"))["case_id"] == made.case_id
    assert sorted(path.name for path in folder.iterdir()) == ["case.json", "data", "runs", "versions"]
    assert cases.get_case(made.case_id).title == "Flood: Tampa/Bay"
    assert list(cases.get_case(made.case_id).bbox) == [-82.9, 27.5, -82.3, 28.1]


def test_a_case_is_found_by_its_id_its_folder_name_or_its_path_and_finding_never_creates_one(tmp_path):
    made = cases.create_case("Find Me")
    folder = cases.find_case(made.case_id)

    assert cases.find_case("Find Me") == folder.resolve()
    assert cases.find_case(str(folder)) == folder.resolve() and cases.find_case(folder) == folder.resolve()
    assert cases.find_case("Nobody") is None and not (_root() / "Nobody").exists()
    assert cases.find_case(tmp_path / "elsewhere") is None and not (tmp_path / "elsewhere").exists()
    assert cases.case_overview("Find Me") == cases.case_overview(made.case_id)


def test_a_title_taken_numbers_the_next_folder():
    first, second = cases.create_case("Same"), cases.create_case("Same")

    assert cases.find_case(first.case_id).name == "Same" and cases.find_case(second.case_id).name == "Same 2"


def test_the_list_is_the_folders_newest_first_and_a_folder_is_read_from_disk_not_a_registry():
    older, newer = cases.create_case("Older"), cases.create_case("Newer")
    (_root() / "not a case").mkdir()
    (_root() / ".hidden").mkdir()

    assert [row.case_id for row in cases.list_cases()] == [newer.case_id, older.case_id]
    cases._FOUND.clear()
    assert cases.find_case(older.case_id).name == "Older"


def test_an_sdk_case_has_an_identity_and_lists_beside_the_chat_cases(tmp_path):
    opened = case("notebook")
    again = case("notebook")
    outside = case(tmp_path / "anywhere")

    held = {row.title: row.case_id for row in cases.list_cases()}
    assert set(held) == {"notebook"} and cases.find_case(held["notebook"]) == opened.root == again.root
    assert cases.get_case(json.loads((outside.root / "case.json").read_text(encoding="utf-8"))["case_id"]).title == "anywhere"


def test_the_case_root_is_a_setting(user_settings, tmp_path):
    user_settings(CASES_ROOT=str(tmp_path / "mine"))

    made = cases.create_case("Moved root")

    assert cases.find_case(made.case_id).parent == tmp_path / "mine" and case("by-name").root.parent == tmp_path / "mine"


def test_a_rename_retitles_and_moves_the_folder_with_its_id():
    made = cases.create_case("Untitled Case")
    folder = cases.find_case(made.case_id)
    (folder / "case.py").write_text("print('hi')\n", encoding="utf-8")

    renamed = cases.rename_case(made.case_id, "Dye release")

    moved = cases.find_case(made.case_id)
    assert renamed.case_id == made.case_id and renamed.title == "Dye release"
    assert moved.name == "Dye release" and not folder.exists() and (moved / "case.py").is_file()


def test_a_rename_is_refused_while_a_run_is_under_way():
    made = cases.create_case("Running")
    folder = cases.find_case(made.case_id)
    Lease(folder, "01RUNAAAAAAAAAAAAAAAAAAAAA").write(status="starting", beat=__import__("time").time())

    with pytest.raises(DeclarationError) as refused:
        cases.rename_case(made.case_id, "Renamed")
    assert refused.value.error_code == "CASE_RUN_LIVE" and cases.find_case(made.case_id).name == "Running"


def test_the_area_pins_and_clears():
    made = cases.create_case("Area")

    assert list(cases.set_case_bbox(made.case_id, [1.0, 2.0, 3.0, 4.0]).bbox) == [1.0, 2.0, 3.0, 4.0]
    assert cases.set_case_bbox(made.case_id, None).bbox is None


def test_a_delete_removes_the_folder_and_an_unknown_id_refuses():
    made = cases.create_case("Doomed")
    folder = cases.find_case(made.case_id)

    cases.delete_case(made.case_id)

    assert not folder.exists() and cases.get_case(made.case_id) is None and cases.list_cases() == []
    with pytest.raises(DeclarationError) as refused:
        cases.delete_case(made.case_id)
    assert refused.value.error_code == "CASE_NOT_FOUND"


def test_the_overview_reads_the_models_the_runs_and_the_script_off_the_folder():
    made = cases.create_case("Ran")
    folder = cases.find_case(made.case_id)
    (folder / "case.py").write_text("flow = case.model('dye')\n", encoding="utf-8")
    (folder / "trid3nt.lock").write_text(json.dumps({"fetched": {}, "models": {
        "flow": {"template": {"name": "telemac_dye_release"}, "model": "ab" * 32}}}), encoding="utf-8")
    (folder / "runs" / "run_journal.jsonl").write_text(json.dumps({
        "run_id": "01RUN", "model": "flow", "version": "ab" * 32, "recorded_at": "t",
        "outputs": [{"uri": "a"}, {"uri": "b"}]}) + "\n", encoding="utf-8")

    seen = cases.case_overview(made.case_id)

    assert seen["models"] == {"flow": {"template": "telemac_dye_release", "version": "ab" * 32}}
    assert seen["runs"] == [{"run_id": "01RUN", "model": "flow", "version": "ab" * 32, "recorded_at": "t", "outputs": 2}]
    assert seen["script"] == "flow = case.model('dye')\n"
    assert cases.case_overview(cases.create_case("Empty").case_id) == {"models": {}, "runs": [], "script": ""}


def test_the_overview_of_a_chat_case_reads_the_version_snapshots_and_each_run_folders_journal():
    made = cases.create_case("Chat ran")
    folder = cases.find_case(made.case_id)
    (folder / "versions" / f"{'ef' * 32}.lock").write_text(json.dumps({"models": {
        "telemac_dye_release": {"template": {"name": "telemac_dye_release"}, "model": "ef" * 32}}}), encoding="utf-8")
    (folder / "runs" / "01RUN" / "runs").mkdir(parents=True)
    (folder / "runs" / "01RUN" / "runs" / "run_journal.jsonl").write_text(
        json.dumps({"run_id": "01RUN", "template": "telemac_dye_release", "outputs": []}) + "\n", encoding="utf-8")

    seen = cases.case_overview(made.case_id)

    assert seen["models"]["telemac_dye_release"]["version"] == "ef" * 32
    assert [(row["run_id"], row["model"]) for row in seen["runs"]] == [("01RUN", "telemac_dye_release")]


def test_a_notebook_runs_layers_are_the_cases_layers_read_off_its_journals():
    made = cases.create_case("Notebook ran")
    folder = cases.find_case(made.case_id)
    depth = {"layer_id": "depth-1", "name": "Depth", "layer_type": "raster", "uri": "s3://runs/01RUN/depth.tif"}
    (folder / "runs" / "run_journal.jsonl").write_text(json.dumps({"run_id": "01RUN", "outputs": [depth]}) + "\n")
    (folder / "runs" / "01CHAT" / "runs").mkdir(parents=True)
    (folder / "runs" / "01CHAT" / "runs" / "run_journal.jsonl").write_text(json.dumps({"run_id": "01CHAT", "outputs": [
        {**depth, "name": "Depth again"}, {**depth, "layer_id": "mesh-1", "layer_type": "mesh", "uri": "s3://runs/01CHAT/m.slf"},
        {"uri": "malformed"}]}) + "\n")

    seen = cases.case_layers(made.case_id)

    assert [(row["layer_id"], row["name"], row["uri"]) for row in seen] == [
        ("depth-1", "Depth again", "s3://runs/01RUN/depth.tif"), ("mesh-1", "Depth", "s3://runs/01CHAT/m.slf")]
    assert cases.case_layers(cases.create_case("Empty").case_id) == []


def test_an_export_unzipped_anywhere_opens_as_the_same_case_byte_for_byte(tmp_path):
    held = case("shared")
    uri, row = held.take(str(_pinned_file(tmp_path)))
    (held.root / "case.py").write_text("flow = case.model('dye')\n", encoding="utf-8")
    (held.root / "runs" / "run_journal.jsonl").write_text('{"run_id": "01RUN"}\n', encoding="utf-8")
    (held.root / "cache").mkdir()
    (held.root / "cache" / "scratch.bin").write_bytes(b"rebuilt by any run")

    packed = held.export(tmp_path / "shared.zip")

    names = zipfile.ZipFile(packed).namelist()
    assert not [name for name in names if "/cache/" in name] and f"shared/{row['uri']}" in names
    zipfile.ZipFile(packed).extractall(tmp_path / "unzipped")
    opened = case(tmp_path / "unzipped" / "shared")
    for path in sorted(held.root.rglob("*")):
        relative = path.relative_to(held.root)
        if path.is_file() and relative.parts[0] != "cache":
            assert (opened.root / relative).read_bytes() == path.read_bytes(), relative
    assert opened.take(uri)[1]["sha256"] == row["sha256"]
    assert json.loads((opened.root / "case.json").read_text(encoding="utf-8"))["case_id"] == cases.get_case(
        json.loads((held.root / "case.json").read_text(encoding="utf-8"))["case_id"]).case_id


def test_a_light_export_leaves_out_runs_and_pinned_data_but_keeps_the_lock_and_template_sources(tmp_path):
    from trid3nt.workspace.lock import Lock

    held = case("light")
    uri, row = held.take(str(_pinned_file(tmp_path)))
    source = b"TEMPLATE = 1\n"
    import hashlib

    digest = hashlib.sha256(source).hexdigest()
    (held.root / "data" / f"{digest}.py").write_bytes(source)
    (held.root / "runs" / "run_journal.jsonl").write_text('{"run_id": "01RUN"}\n', encoding="utf-8")
    with Lock.edited(held.root) as lock:
        lock.data["fetched"] = {"bed": {"uri": row["uri"], "sha256": row["sha256"]}}
        lock.data["called_templates"] = {"dye": {"sha256": digest}}

    names = zipfile.ZipFile(held.export(tmp_path / "light.zip", data=False)).namelist()
    assert "light/trid3nt.lock" in names and f"light/data/{digest}.py" in names
    assert f"light/{row['uri']}" not in names and not [name for name in names if "/runs/" in name]
    full = zipfile.ZipFile(held.export(tmp_path / "full.zip")).namelist()
    assert f"light/{row['uri']}" in full and "light/runs/run_journal.jsonl" in full


def test_an_export_of_an_unknown_case_refuses(tmp_path):
    with pytest.raises(DeclarationError) as refused:
        cases.export_case("01ARZ3NDEKTSV4RRFFQ69G5FAV", tmp_path / "x.zip")
    assert refused.value.error_code == "CASE_NOT_FOUND"


def _pinned_file(tmp_path: Path) -> Path:
    path = tmp_path / "bed.csv"
    path.write_text("x,y\n1,2\n", encoding="utf-8")
    return path
