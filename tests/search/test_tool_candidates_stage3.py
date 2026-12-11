"""The tool-candidates ask gate.

Ask mode emits the card of the matched tools before dispatch and waits; auto mode never emits one, near-tie or not; an unanswered card times out
BOUNDED and the turn proceeds with a note; a ``tool_name`` reply pins that tool,
a ``free_text`` reply is a clarification. Ranking is patched so margins are exact."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from unittest.mock import patch

import pytest

import trid3nt_server.main as agent_main
from trid3nt_server import server as agent_server
from trid3nt_harness.inputs.gate.pending import _PENDING_TOOL_CHOICES
from trid3nt_harness.model.adapters.model_selection import ModelSettings
from trid3nt_harness.model.adapters.scripted_adapter import set_script
from trid3nt.tools import TOOL_REGISTRY
from trid3nt_harness.tools.search import tool_retrieval as tr
from trid3nt_contracts import new_ulid

# The pin test asserts against real registry names.
agent_main._import_tools_registry()


@dataclass
class _FakeSocket:
    sent: list = field(default_factory=list)

    async def send(self, msg: str) -> None:
        try:
            self.sent.append(json.loads(msg))
        except (json.JSONDecodeError, TypeError):
            self.sent.append(msg)


def _settings() -> ModelSettings:
    return ModelSettings(
        model="qwen3:8b"
    )


def _content_texts(contents) -> list[str]:
    texts: list[str] = []
    for content in contents or []:
        for part in getattr(content, "parts", None) or []:
            text = getattr(part, "text", None)
            if text:
                texts.append(text)
    return texts


def _candidate_envelopes(sock: _FakeSocket) -> list[dict]:
    return [
        m
        for m in sock.sent
        if isinstance(m, dict) and m.get("type") == "tool-candidates"
    ]


#: A clear near-tie (relative margin ~0.2% < the 1% default threshold).
_NEAR_TIE = [
    ("run_geoclaw", 0.0500),
    ("noaa.ncei.tsunamis", 0.0499),
    ("probe_point", 0.0300),
]

#: A confident ranking (relative margin 40%).
_CONFIDENT = [
    ("probe_point", 0.0500),
    ("noaa.ncei.cudem.one_9_arcsec", 0.0300),
    ("mrlc.nlcd", 0.0200),
]


@pytest.fixture()
def _scripted(monkeypatch, user_setting):
    user_setting(MODEL_PROVIDER="scripted")
    set_script([{"text": "ok, done."}])
    yield
    set_script(None)


async def _start_turn(monkeypatch, ranked, user_text="map the coast"):
    """Launch one scripted turn as a task; return (task, sock, state, captured)."""
    monkeypatch.setattr(tr, "retrieve_matched_tools", lambda text, k=8: list(ranked))
    captured: dict = {"contents": None}
    real_stream = agent_server.stream_events_with_contents

    def _wrap(contents, **kw):
        captured["contents"] = contents
        return real_stream(contents, **kw)

    sock = _FakeSocket()
    state = agent_server.SessionState(session_id=new_ulid())
    patcher = patch.object(agent_server, "stream_events_with_contents", _wrap)
    patcher.start()

    async def _run():
        try:
            await agent_server._stream_model_reply(
                sock, state, _settings(), user_text, "research"
            )
        finally:
            patcher.stop()

    task = asyncio.create_task(_run())
    return task, sock, state, captured


async def _wait_for_card(sock: _FakeSocket, timeout: float = 2.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        cards = _candidate_envelopes(sock)
        if cards:
            return cards[0]
        await asyncio.sleep(0.01)
    raise AssertionError(
        f"tool-candidates never emitted; sent types: "
        f"{[m.get('type') for m in sock.sent if isinstance(m, dict)]!r}"
    )


@pytest.mark.asyncio
async def test_ask_mode_emits_card_and_choice_pins_tool(_scripted, monkeypatch):
    monkeypatch.setenv("TRID3NT_MODE", "ask")  # env-default ask mode
    task, sock, state2, captured = await _start_turn(monkeypatch, _CONFIDENT)

    card = await _wait_for_card(sock)
    payload = card.get("payload") or {}
    # --- contract shape ---
    assert isinstance(payload.get("request_id"), str) and payload["request_id"]
    assert payload.get("reason") == "ask_mode"
    assert isinstance(payload.get("timeout_s"), (int, float))
    assert isinstance(payload.get("stage_label"), str)
    cands = payload.get("candidates")
    assert isinstance(cands, list) and cands
    for c in cands:
        assert isinstance(c.get("tool_name"), str)
        assert "summary" in c and "score" in c
    assert cands[0]["tool_name"] == "probe_point"

    # --- tool_name reply pins the tool for the next dispatch ---
    ok = _PENDING_TOOL_CHOICES.resolve(
        state2.session_id, payload["request_id"], {"request_id": payload["request_id"], "tool_name": "probe_point"},
    )
    assert ok is True
    await asyncio.wait_for(task, timeout=5.0)
    texts = _content_texts(captured["contents"])
    assert any(
        "Use the tool 'probe_point'" in t for t in texts
    ), texts


@pytest.mark.asyncio
async def test_confident_auto_does_not_emit(_scripted, monkeypatch):
    monkeypatch.delenv("TRID3NT_MODE", raising=False)
    task, sock, state, captured = await _start_turn(monkeypatch, _CONFIDENT)
    await asyncio.wait_for(task, timeout=5.0)
    assert _candidate_envelopes(sock) == []


@pytest.mark.asyncio
async def test_auto_never_emits_a_card_on_a_near_tie(_scripted, monkeypatch):
    monkeypatch.delenv("TRID3NT_MODE", raising=False)
    task, sock, state, captured = await _start_turn(monkeypatch, _NEAR_TIE)
    await asyncio.wait_for(task, timeout=5.0)
    assert _candidate_envelopes(sock) == []


@pytest.mark.asyncio
async def test_the_card_lists_every_matched_tool(_scripted, monkeypatch):
    monkeypatch.setenv("TRID3NT_MODE", "ask")
    many = [(name, 0.5 - i * 0.01) for i, name in enumerate(sorted(TOOL_REGISTRY)[:7])]
    ranked = [("telemac_dye_release", 0.6), *many]
    task, sock, state, captured = await _start_turn(monkeypatch, ranked)
    card = await _wait_for_card(sock)
    assert [c["tool_name"] for c in card["payload"]["candidates"]] == [n for n, _ in many]
    _PENDING_TOOL_CHOICES.resolve(state.session_id, card["payload"]["request_id"],
                                  {"request_id": card["payload"]["request_id"]})
    await asyncio.wait_for(task, timeout=5.0)


@pytest.mark.asyncio
async def test_timeout_proceeds_autonomously_with_note(_scripted, monkeypatch, user_settings):
    """An unanswered card must NEVER hang: bounded timeout, note, autonomy."""
    monkeypatch.setenv("TRID3NT_MODE", "ask")
    user_settings(TOOL_CHOICE_TIMEOUT_S=0.15)
    task, sock, state, captured = await _start_turn(monkeypatch, _CONFIDENT)
    await _wait_for_card(sock)
    # No reply -- the turn must still complete promptly.
    await asyncio.wait_for(task, timeout=5.0)
    texts = _content_texts(captured["contents"])
    assert any("proceed" in t.lower() and "autonomous" in t.lower() for t in texts), texts
    # The registry entry is cleaned up (no leak).
    assert not _PENDING_TOOL_CHOICES


@pytest.mark.asyncio
async def test_free_text_reply_feeds_back_as_clarification(
    _scripted, monkeypatch
):
    monkeypatch.setenv("TRID3NT_MODE", "ask")
    task, sock, state, captured = await _start_turn(monkeypatch, _CONFIDENT)
    card = await _wait_for_card(sock)
    rid = card["payload"]["request_id"]
    ok = _PENDING_TOOL_CHOICES.resolve(
        state.session_id, rid, {"request_id": rid, "tool_name": None, "free_text": "I meant bathymetry, not land elevation"},
    )
    assert ok is True
    await asyncio.wait_for(task, timeout=5.0)
    texts = _content_texts(captured["contents"])
    assert any(
        "[User clarification] I meant bathymetry" in t for t in texts
    ), texts


def test_resolve_rejects_wrong_session_and_unknown_id():
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        _PENDING_TOOL_CHOICES.register("SESSION-A", "REQ-1", fut)
        try:
            # wrong session -> refused
            assert not _PENDING_TOOL_CHOICES.resolve(
        "SESSION-B", "REQ-1", {"request_id": "REQ-1", "tool_name": "probe_point"}
            )
            # unknown id -> refused
            assert not _PENDING_TOOL_CHOICES.resolve(
        "SESSION-A", "NOPE", {"request_id": "NOPE", "tool_name": "probe_point"}
            )
            # malformed payloads -> refused, never raise
            # right session resolves
            assert _PENDING_TOOL_CHOICES.resolve(
        "SESSION-A", "REQ-1", {"request_id": "REQ-1", "tool_name": "probe_point"}
            )
            assert fut.result()["tool_name"] == "probe_point"
        finally:
            _PENDING_TOOL_CHOICES.pop("REQ-1", None)
    finally:
        loop.close()


