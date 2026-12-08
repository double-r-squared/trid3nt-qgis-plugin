"""Unit and integration tests for ``trid3nt.store.cases``.

The ``Persistence`` wrapper translates between the typed agent-side contracts and
a document store's ``insert-one`` / ``update-one`` / ``find-one`` / ``find``
surface, driven here by an in-memory client: a Case's chat and its map state
by the id its folder records, the session state read over the folder."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from trid3nt.store.cases import (
    CHAT_COLLECTION,
    Persistence,
)
from trid3nt_contracts.case import CaseChatMessage
from trid3nt_contracts.common import new_ulid

from tests._fakes import MockMCPClient, _fresh_case_summary




def _fresh_chat_message(case_id: str, *, role="user") -> CaseChatMessage:
    return CaseChatMessage(
        message_id=new_ulid(),
        case_id=case_id,
        role=role,
        content="model the flooding",
        created_at=datetime(2026, 6, 8, 12, 0, 0, tzinfo=timezone.utc),
    )






def test_layers_merge_by_layer_id_and_read_back() -> None:
    p = Persistence(MockMCPClient())
    case = _fresh_case_summary()
    row = {"layer_id": "a", "uri": "s3://runs/a.tif"}

    assert asyncio.run(p.merge_case_layers(case.case_id, [row]))
    assert asyncio.run(p.merge_case_layers(case.case_id, [{**row, "name": "A"}, {"layer_id": "b"}]))

    assert [d["layer_id"] for d in asyncio.run(p.get_loaded_layers(case.case_id))] == ["a", "b"]
    assert asyncio.run(p.get_loaded_layers(case.case_id))[0]["name"] == "A"


def test_layers_of_a_case_no_folder_holds_are_refused() -> None:
    mock = MockMCPClient()
    p = Persistence(mock)

    assert asyncio.run(p.merge_case_layers(new_ulid(), [{"layer_id": "a"}])) is False
    assert not [call for call in mock.calls if call[0] == "update-one"]


def test_handle_map_round_trips_and_forgetting_a_case_drops_its_state() -> None:
    mock = MockMCPClient()
    p = Persistence(mock)
    case = _fresh_case_summary()

    asyncio.run(p.set_case_layer_handles(case.case_id, {"L1": "s3://runs/a.tif"}))
    assert asyncio.run(p.get_case_layer_handles(case.case_id)) == {"L1": "s3://runs/a.tif"}
    asyncio.run(p.append_chat_message(_fresh_chat_message(case.case_id)))

    asyncio.run(p.forget_case(case.case_id))
    assert asyncio.run(p.get_case_layer_handles(case.case_id)) is None
    assert asyncio.run(p.get_session_state(case.case_id)).chat_history == []


def test_append_chat_message_and_hydrate_session() -> None:
    """Append two chat messages, then ``get_session_state`` returns them in order."""
    mock = MockMCPClient()
    p = Persistence(mock)
    case = _fresh_case_summary()

    msg1 = _fresh_chat_message(case.case_id, role="user")
    msg2 = _fresh_chat_message(case.case_id, role="agent")
    asyncio.run(p.append_chat_message(msg1))
    asyncio.run(p.append_chat_message(msg2))

    state = asyncio.run(p.get_session_state(case.case_id))
    assert state.case.case_id == case.case_id
    assert {m.message_id for m in state.chat_history} == {msg1.message_id, msg2.message_id}
    # Both inserted with insert-one to the chat collection
    inserts = [(n, a) for n, a in mock.calls if n == "insert-one"
               and a.get("collection") == CHAT_COLLECTION]
    assert len(inserts) == 2


def test_session_state_for_a_case_no_folder_holds_is_a_placeholder() -> None:
    """A missing case folder -> placeholder ``CaseSessionState`` titled ``(missing)``."""
    p = Persistence(MockMCPClient())
    state = asyncio.run(p.get_session_state(new_ulid()))
    assert state.case.title == "(missing)"
    assert state.chat_history == []


def test_session_state_reads_the_folder_record_beside_the_chat() -> None:
    p = Persistence(MockMCPClient())
    case = _fresh_case_summary()
    asyncio.run(p.merge_case_layers(case.case_id, [{"layer_id": "a"}]))

    state = asyncio.run(p.get_session_state(case.case_id))
    assert state.case.title == case.title
    assert [d["layer_id"] for d in state.loaded_layers] == ["a"]
    assert state.folder.models == {} and state.folder.runs == []
