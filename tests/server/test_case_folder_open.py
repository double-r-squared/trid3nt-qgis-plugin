"""A chat case is a case folder: made on create, listed from the folders, and a case that already ran opens from what
its folder holds - its models, the runs and the script - with no card and no state kept apart from the folder."""

from __future__ import annotations

import asyncio
import json

import pytest

from trid3nt.store.cases import DEFAULT_DATABASE, FileMCPClient, Persistence
from trid3nt.workspace import cases
from trid3nt_contracts.case import CaseCommandEnvelopePayload
from trid3nt_contracts.common import new_ulid
from trid3nt_server import server as server_mod
from trid3nt_server.server import (
    SessionState,
    _emit_case_open,
    _handle_case_command,
    get_persistence,
    set_persistence,
)

from tests._fakes import MockWebSocket


@pytest.fixture()
def persistence(tmp_path):
    saved = get_persistence()
    held = Persistence(FileMCPClient(base_dir=tmp_path / "db"))
    set_persistence(held)
    yield held
    set_persistence(saved)


def _command(ws, state, command, **fields):
    asyncio.run(_handle_case_command(ws, state, CaseCommandEnvelopePayload(command=command, **fields)))


def test_a_created_chat_case_is_a_folder_titled_and_identified_in_case_json(persistence):
    ws, state = MockWebSocket(), SessionState(session_id=new_ulid())

    _command(ws, state, "create", args={"title": "Dye release"})

    folder = cases.find_case(state.active_case_id)
    assert folder.name == "Dye release"
    assert json.loads((folder / "case.json").read_text(encoding="utf-8"))["case_id"] == state.active_case_id
    listed = next(env for env in ws.sent if env["type"] == "case-list")["payload"]["cases"]
    assert [row["case_id"] for row in listed] == [state.active_case_id]


def test_the_list_is_the_folders_a_notebook_case_included(persistence):
    from trid3nt import case

    ws, state = MockWebSocket(), SessionState(session_id=new_ulid())
    notebook = case("from-a-notebook")

    asyncio.run(server_mod._emit_case_list(ws, state, force=True))

    listed = next(env for env in ws.sent if env["type"] == "case-list")["payload"]["cases"]
    assert [row["title"] for row in listed] == ["from-a-notebook"]
    assert cases.find_case(listed[0]["case_id"]) == notebook.root


def test_a_case_that_already_ran_opens_with_its_models_runs_and_script_and_no_card(persistence):
    made = cases.create_case("Already ran")
    folder = cases.find_case(made.case_id)
    (folder / "case.py").write_text("flow = case.model('telemac_dye_release')\n", encoding="utf-8")
    (folder / "trid3nt.lock").write_text(json.dumps({"fetched": {}, "models": {
        "flow": {"template": {"name": "telemac_dye_release"}, "model": "cd" * 32}}}), encoding="utf-8")
    (folder / "runs" / "run_journal.jsonl").write_text(json.dumps({
        "run_id": "01RUN", "model": "flow", "version": "cd" * 32, "recorded_at": "t", "outputs": [{"uri": "a"}]}) + "\n",
        encoding="utf-8")
    ws, state = MockWebSocket(), SessionState(session_id=new_ulid())

    asyncio.run(_emit_case_open(ws, state, made.case_id))

    assert [env["type"] for env in ws.sent] == ["case-open"]
    opened = ws.sent[0]["payload"]["session_state"]
    assert opened["case"]["title"] == "Already ran" and opened["chat_history"] == []
    assert opened["folder"]["models"]["flow"] == {"template": "telemac_dye_release", "version": "cd" * 32}
    assert opened["folder"]["runs"][0]["run_id"] == "01RUN" and "case.model" in opened["folder"]["script"]


def test_opening_a_case_no_folder_holds_emits_an_empty_open(persistence):
    ws, state = MockWebSocket(), SessionState(session_id=new_ulid())

    asyncio.run(_emit_case_open(ws, state, new_ulid()))

    assert ws.sent[0]["payload"]["session_state"] is None


def test_the_lifecycle_keeps_no_second_registry(persistence, tmp_path):
    ws, state = MockWebSocket(), SessionState(session_id=new_ulid())
    _command(ws, state, "create", args={"title": "One"})
    case_id = state.active_case_id
    _command(ws, state, "rename", case_id=case_id, args={"title": "Two"})
    _command(ws, state, "set-bbox", case_id=case_id, args={"bbox": [1.0, 2.0, 3.0, 4.0]})
    asyncio.run(persistence.merge_case_layers(case_id, [{"layer_id": "a"}]))

    assert cases.find_case(case_id).name == "Two" and list(cases.get_case(case_id).bbox) == [1.0, 2.0, 3.0, 4.0]
    kept = sorted(path.name for path in (tmp_path / "db" / DEFAULT_DATABASE).glob("*.json"))
    assert "projects.json" not in kept and "case_state.json" in kept

    _command(ws, state, "delete", case_id=case_id)

    assert cases.find_case(case_id) is None
    assert json.loads((tmp_path / "db" / DEFAULT_DATABASE / "case_state.json").read_text(encoding="utf-8")) == {}
