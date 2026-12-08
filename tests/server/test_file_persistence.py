"""File-backed Persistence: the substrate under the unmodified wrapper.

``FileMCPClient`` satisfies ``MCPClientProtocol`` against per-collection JSON
files, so every typed contract the wrapper serializes round-trips through it -
a Case's layer state and its forgetting across instances, chat append and
rehydration, atomic writes, the default-on env semantics and the startup wiring."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from trid3nt.store.cases import (
    CASE_STATE_COLLECTION,
    CHAT_COLLECTION,
    DEFAULT_DATABASE,
    DEV_PERSISTENCE_DIR_ENV,
    DEV_PERSISTENCE_ENABLED_ENV,
    FileMCPClient,
    Persistence,
    is_dev_persistence_enabled,
    make_file_persistence,
)
from trid3nt_contracts.case import CaseChatMessage, CaseSummary
from trid3nt_contracts.common import new_ulid


def _fresh_case(title: str = "Hurricane Ian - Fort Myers flood scenario") -> CaseSummary:
    """A case folder under the test's case root, as its summary."""
    from trid3nt.workspace.cases import create_case

    return create_case(title, bbox=(-82.0, 26.5, -81.8, 26.7))


def _fresh_chat(case_id: str, role: str, content: str, *, when: datetime) -> CaseChatMessage:
    return CaseChatMessage(
        message_id=new_ulid(),
        case_id=case_id,
        role=role,
        content=content,
        created_at=when,
    )


def test_file_mcp_round_trip_case_state(tmp_path: Path) -> None:
    """A Case's layer rows land in the case_state JSON file and read back across a restart."""
    p = Persistence(FileMCPClient(base_dir=tmp_path))
    case = _fresh_case()

    assert asyncio.run(p.merge_case_layers(case.case_id, [{"layer_id": "a", "uri": "s3://runs/a.tif"}]))

    expected_path = tmp_path / DEFAULT_DATABASE / f"{CASE_STATE_COLLECTION}.json"
    assert expected_path.exists(), f"case_state.json not written at {expected_path}"
    assert case.case_id in json.loads(expected_path.read_text(encoding="utf-8"))
    p2 = Persistence(FileMCPClient(base_dir=tmp_path))
    assert [d["layer_id"] for d in asyncio.run(p2.get_loaded_layers(case.case_id))] == ["a"]


def test_file_mcp_forget_persists_across_restart(tmp_path: Path) -> None:
    """Forgetting a Case drops its chat and layer state, and the drop persists across restart."""
    p = Persistence(FileMCPClient(base_dir=tmp_path))
    case = _fresh_case()
    asyncio.run(p.merge_case_layers(case.case_id, [{"layer_id": "a"}]))
    asyncio.run(p.append_chat_message(_fresh_chat(
        case.case_id, "user", "hello", when=datetime(2026, 6, 8, 12, 0, 0, tzinfo=timezone.utc))))

    asyncio.run(p.forget_case(case.case_id))
    p3 = Persistence(FileMCPClient(base_dir=tmp_path))
    assert asyncio.run(p3.get_loaded_layers(case.case_id)) == []
    assert asyncio.run(p3.get_session_state(case.case_id)).chat_history == []


def test_file_mcp_chat_round_trip(tmp_path: Path) -> None:
    """Append chat messages; get_session_state hydrates in order."""
    p = Persistence(FileMCPClient(base_dir=tmp_path))
    case = _fresh_case()

    m1 = _fresh_chat(case.case_id, "user", "first turn",
                     when=datetime(2026, 6, 8, 12, 0, 0, tzinfo=timezone.utc))
    m2 = _fresh_chat(case.case_id, "agent", "ack",
                     when=datetime(2026, 6, 8, 12, 0, 1, tzinfo=timezone.utc))
    m3 = _fresh_chat(case.case_id, "user", "second turn",
                     when=datetime(2026, 6, 8, 12, 0, 2, tzinfo=timezone.utc))
    asyncio.run(p.append_chat_message(m1))
    asyncio.run(p.append_chat_message(m2))
    asyncio.run(p.append_chat_message(m3))

    # chat_messages.json was written
    chat_path = tmp_path / DEFAULT_DATABASE / f"{CHAT_COLLECTION}.json"
    assert chat_path.exists()

    state = asyncio.run(p.get_session_state(case.case_id))
    assert state.case.case_id == case.case_id
    assert [m.content for m in state.chat_history] == [
        "first turn",
        "ack",
        "second turn",
    ]


def test_file_mcp_atomic_writes_survive_partial_tmp(tmp_path: Path) -> None:
    """An orphaned ``.tmp`` from a crashed write does NOT corrupt the store.

    A crash after the tmp write and before the ``os.replace`` must leave the next
    read on the committed file."""
    p = Persistence(FileMCPClient(base_dir=tmp_path))
    case_a = _fresh_case("committed")
    asyncio.run(p.merge_case_layers(case_a.case_id, [{"layer_id": "a"}]))

    coll_path = tmp_path / DEFAULT_DATABASE / f"{CASE_STATE_COLLECTION}.json"
    assert coll_path.exists()

    # Simulate an orphaned tmp from a partial earlier write - corrupt content.
    orphan_tmp = coll_path.with_suffix(coll_path.suffix + ".tmp")
    orphan_tmp.write_text("this is not valid json {{{", encoding="utf-8")

    # A fresh client over the same dir should still read the committed file.
    p2 = Persistence(FileMCPClient(base_dir=tmp_path))
    assert [d["layer_id"] for d in asyncio.run(p2.get_loaded_layers(case_a.case_id))] == ["a"]

    # A subsequent successful write replaces the committed file (the orphan tmp is harmless).
    case_b = _fresh_case("second commit")
    assert asyncio.run(p2.merge_case_layers(case_b.case_id, [{"layer_id": "b"}]))
    assert asyncio.run(p2.get_loaded_layers(case_b.case_id))


def test_file_mcp_delete_one_removes_the_document(tmp_path: Path) -> None:
    """The declarative step ledger REAPS a finished attempt, so the shim deletes."""
    client = FileMCPClient(base_dir=tmp_path)
    coll = "declarative_run_ledgers"

    async def _drive() -> tuple[dict, dict, dict]:
        await client.call_tool("update-one", {
            "database": DEFAULT_DATABASE, "collection": coll,
            "filter": {"_id": "k1"}, "update": {"$set": {"_id": "k1", "n": 1}},
            "upsert": True,
        })
        gone = await client.call_tool("delete-one", {
            "database": DEFAULT_DATABASE, "collection": coll, "filter": {"_id": "k1"},
        })
        after = await client.call_tool("find-one", {
            "database": DEFAULT_DATABASE, "collection": coll, "filter": {"_id": "k1"},
        })
        again = await client.call_tool("delete-one", {
            "database": DEFAULT_DATABASE, "collection": coll, "filter": {"_id": "k1"},
        })
        return gone, after, again

    gone, after, again = asyncio.run(_drive())
    assert gone["deletedCount"] == 1
    assert after["document"] is None
    assert again["deletedCount"] == 0          # deleting nothing is not an error


def test_is_dev_persistence_enabled_default_on_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ``TRID3NT_DEV_PERSISTENCE`` env → enabled by default."""
    monkeypatch.delenv(DEV_PERSISTENCE_ENABLED_ENV, raising=False)
    assert is_dev_persistence_enabled() is True


def test_is_dev_persistence_enabled_off_when_explicitly_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``TRID3NT_DEV_PERSISTENCE=0`` disables."""
    monkeypatch.setenv(DEV_PERSISTENCE_ENABLED_ENV, "0")
    assert is_dev_persistence_enabled() is False


def test_is_dev_persistence_enabled_on_when_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``TRID3NT_DEV_PERSISTENCE=1`` engages."""
    monkeypatch.setenv(DEV_PERSISTENCE_ENABLED_ENV, "1")
    assert is_dev_persistence_enabled() is True


def test_maybe_bind_dev_persistence_engages_file_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``main._maybe_bind_dev_persistence`` binds a FilePersistence singleton.

    With no MCP env vars and no prior binding it engages the file substrate."""
    from trid3nt_server.main import _maybe_bind_dev_persistence
    from trid3nt_server.server import (
        get_persistence,
        set_persistence,
    )

    # Clear any prior binding from other tests.
    set_persistence(None)
    monkeypatch.delenv("TRID3NT_MONGO_MCP_STDIO", raising=False)
    monkeypatch.delenv("TRID3NT_MONGO_MCP_URL", raising=False)
    monkeypatch.delenv(DEV_PERSISTENCE_ENABLED_ENV, raising=False)
    monkeypatch.setenv(DEV_PERSISTENCE_DIR_ENV, str(tmp_path))

    try:
        _maybe_bind_dev_persistence()
        p = get_persistence()
        assert p is not None

        # Smoke check: a Case's state through the bound singleton lands a JSON file in the override dir.
        case = _fresh_case()
        assert asyncio.run(p.merge_case_layers(case.case_id, [{"layer_id": "a"}]))
        assert (tmp_path / DEFAULT_DATABASE / f"{CASE_STATE_COLLECTION}.json").exists()
    finally:
        set_persistence(None)


def test_maybe_bind_dev_persistence_respects_disable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``TRID3NT_DEV_PERSISTENCE=0`` keeps the singleton unbound."""
    from trid3nt_server.main import _maybe_bind_dev_persistence
    from trid3nt_server.server import get_persistence, set_persistence

    set_persistence(None)
    monkeypatch.delenv("TRID3NT_MONGO_MCP_STDIO", raising=False)
    monkeypatch.setenv(DEV_PERSISTENCE_ENABLED_ENV, "0")
    monkeypatch.setenv(DEV_PERSISTENCE_DIR_ENV, str(tmp_path))

    try:
        _maybe_bind_dev_persistence()
        assert get_persistence() is None
    finally:
        set_persistence(None)


def test_make_file_persistence_default_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    """``make_file_persistence()`` with override env-var lands files there."""
    home = Path(os.environ.get("HOME", "/tmp"))
    # Avoid touching the real ~/.trid3nt — use a tmpdir via env override.
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        monkeypatch.setenv(DEV_PERSISTENCE_DIR_ENV, td)
        p = make_file_persistence()
        case = _fresh_case()
        asyncio.run(p.merge_case_layers(case.case_id, [{"layer_id": "a"}]))
        assert (Path(td) / DEFAULT_DATABASE / f"{CASE_STATE_COLLECTION}.json").exists()
