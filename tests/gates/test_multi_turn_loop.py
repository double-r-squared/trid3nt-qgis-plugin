"""The multi-turn function_call -> function_response loop.

``summarize_tool_result`` compacts the common return shapes; the contents fed
back on each turn carry the call and response pairs, so a second and third tool
call build on the first and a final text turn ends the loop; a dispatch error
rides the function_response rather than raising; the iteration cap fail-stops."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest

from trid3nt_contracts.message import Message
from trid3nt_harness.model.adapters.model_selection import ModelSettings
from trid3nt_harness.model.adapters.adapter import (
    FunctionCallEvent,
    TextDeltaEvent,
    build_contents_from_history,
    stream_events_with_contents,
    summarize_tool_result,
)
from trid3nt.settings import entry
from trid3nt_contracts import new_ulid





#: The step cap a turn takes by default: the MAX_TURN_STEPS dictionary default.
MAX_TURN_ITERATIONS = entry("MAX_TURN_STEPS").engine_default


def test_summarize_tool_result_dict_with_metrics():
    """A dict result with metrics is preserved compactly."""
    result = {
        "wms_url": "https://qgis.example.com/wms?LAYERS=flood-fortmyers",
        "layer_id": "flood-fortmyers-100yr",
        "metrics": {"max_depth_m": 1.21, "mean_depth_m": 0.42, "area_km2": 18.3},
        "bbox": [-82.0, 26.5, -81.7, 26.8],
    }
    summary = summarize_tool_result("sfincs_flood", result)
    assert summary["tool"] == "sfincs_flood"
    assert summary["status"] == "ok"
    # Critical fields the LLM needs to narrate the answer survive the summary.
    assert summary["result"]["metrics"]["max_depth_m"] == 1.21
    assert "wms_url" in summary["result"]
    assert summary["result"]["bbox"] == [-82.0, 26.5, -81.7, 26.8]


def test_summarize_tool_result_error_path():
    """A dispatch error becomes an error-shaped summary, not a raise."""
    err = RuntimeError("dem fetch upstream 503")
    summary = summarize_tool_result("pick", None, error=err)
    assert summary["status"] == "error"
    assert "503" in summary["message"]
    assert summary["error_type"] == "RuntimeError"


def test_summarize_tool_result_none():
    """A ``None`` result falls back to ``{status: "no_result"}``.

    That is the contract for a tool that legitimately returns None; a routing failure
    raises a typed exception instead."""
    summary = summarize_tool_result("generate_chart", None)
    assert summary["status"] == "no_result"


def test_summarize_tool_result_primitive():
    """A primitive (string URL) result is wrapped in {result: ...}."""
    summary = summarize_tool_result("generate_chart", "https://qgis.example.com/wms?LAYERS=x")
    assert summary["status"] == "ok"
    assert "wms" in summary["result"]


def test_summarize_tool_result_oversized_clipped():
    """A megabyte-sized result is clipped to the char budget, not sent raw."""
    # 50 KB string — well over the 4 KB budget.
    big = "x" * 50_000
    summary = summarize_tool_result("openstreetmap.buildings", {"geojson": big, "count": 1})
    encoded = json.dumps(summary)
    assert len(encoded) < 10_000, (
        f"summary not clipped: {len(encoded)} chars (budget = 4000)"
    )
    # The clip marker is present.
    assert "clipped" in encoded or "truncated" in encoded


def test_summarize_tool_result_list_whole_inside_the_budget_truncated_past_it():
    """A list that fits the result budget is read whole; past it, a few items plus a count marker."""
    summary = summarize_tool_result("noaa.nws.alerts.active_nationwide", {"items": list(range(100))})
    assert summary["result"]["items"] == list(range(100))
    nested = {"rows": [{"deep": {"deeper": [1, 2]}, "text": "x" * 300} for _ in range(40)]}
    items = summarize_tool_result("noaa.nws.alerts.active_nationwide", nested)["result"]["rows"]
    # 5 items + 1 "more items" marker = 6.
    assert len(items) == 6
    assert "more items" in items[-1]




def test_build_contents_from_history_collapses_roles():
    """agent/assistant/model roles collapse to 'model'; empty text dropped."""
    history = [
        {"role": "user", "text": "Hello"},
        {"role": "agent", "text": "Hi there"},
        {"role": "assistant", "text": ""},  # dropped
        {"role": "user", "text": "What about Fort Myers?"},
    ]
    contents = build_contents_from_history("Now show me protected areas.", history)
    # 3 history entries (one dropped) + the new user_text.
    assert len(contents) == 4
    assert contents[0].role == "user"
    assert contents[1].role == "model"  # agent → model
    assert contents[2].role == "user"
    assert contents[3].role == "user"
    assert contents[-1].parts[0].text == "Now show me protected areas."




def test_build_function_call_and_response_content_pair():
    """The (function_call, function_response) Content pair is well-formed."""
    call_content = Message.call(
        "search", {"query": "Fort Myers, FL"}, call_id="call-1"
    )
    assert call_content.role == "model"
    assert call_content.parts[0].call.name == "search"
    assert call_content.parts[0].call.args == {"query": "Fort Myers, FL"}

    resp_content = Message.response(
        "search",
        {"tool": "search", "status": "ok", "result": {"bbox": [1, 2, 3, 4]}},
        call_id="call-1",
    )
    assert resp_content.role == "user"
    fr = resp_content.parts[0].response
    assert fr.name == "search"
    assert fr.result["status"] == "ok"




def _make_fake_chunk_with_function_call(name: str, args: dict, call_id: str = "c1"):
    """A fake turn (scripted-provider dict) emitting ONE function call."""
    return {"tool_call": {"name": name, "args": args, "call_id": call_id}}


def _make_fake_chunk_with_text(text: str):
    """A fake turn (scripted-provider dict) emitting one narration delta."""
    return {"text": text}


@pytest.mark.asyncio
async def test_stream_events_with_contents_yields_function_call(fake_llm):
    """stream_events_with_contents demultiplexes a function_call turn."""
    fake_llm.script([
        _make_fake_chunk_with_function_call(
            "search", {"query": "Fort Myers, FL"}, "call-1"
        )
    ])

    contents = build_contents_from_history("Show me Fort Myers.", None)
    events: list = []
    async for evt in stream_events_with_contents(contents):
        events.append(evt)

    assert len(events) == 1
    assert isinstance(events[0], FunctionCallEvent)
    assert events[0].name == "search"
    assert events[0].args == {"query": "Fort Myers, FL"}




@dataclass
class _FakeSocket:
    """Minimal WebSocket shim that records every ``send`` payload."""

    sent: list[str] = field(default_factory=list)

    async def send(self, msg: str) -> None:  # noqa: D401 — protocol shim
        self.sent.append(msg)


@pytest.mark.asyncio
async def test_stream_model_reply_multi_turn_loop(fake_llm):
    """A search and pick each return to the next model round in order."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    fake_llm.script([
        _make_fake_chunk_with_function_call("search", {"kind": "source", "words": "terrain"}, "search-1"),
        _make_fake_chunk_with_function_call("pick", {"decisions": [{"search": "q1", "k": 1}]}, "pick-1"),
        _make_fake_chunk_with_text("The plan needs a value."),
    ])
    dispatched = []

    async def invoke(_ws, _state, name, args):
        dispatched.append((name, args))
        return "q1 source: 1. source" if name == "search" else "checklist: needs a value"

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(model="qwen3:8b")
    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(sock, state, settings, "Find terrain", "research")
    assert [name for name, _ in dispatched] == ["search", "pick"]
    assert dispatched[1][1]["decisions"][0]["search"] == "q1"
    assert len(fake_llm.calls) == 3
    assert any("The plan needs a value" in message for message in sock.sent)


@pytest.mark.asyncio
async def test_unoffered_setting_action_is_not_dispatched_by_the_model(fake_llm):
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    fake_llm.script([
        _make_fake_chunk_with_function_call("set_config", {"name": "AUTO", "value": True}, "bad-1"),
        _make_fake_chunk_with_text("Use Settings for that."),
    ])
    dispatched = []

    async def invoke(_ws, _state, name, args):
        dispatched.append(name)

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=invoke):
        await agent_server._stream_model_reply(sock, state, ModelSettings(model="qwen3:8b"), "Change AUTO", "research")
    assert dispatched == []
    responses = [part.response for message in fake_llm.calls[1]["contents"] for part in message.parts if part.response]
    assert responses and responses[-1].result["status"] == "error"


@pytest.mark.asyncio
async def test_stream_model_reply_tool_error_does_not_kill_loop(fake_llm):
    """Dispatch error is summarized into the function_response; loop continues."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    turn1_chunk = _make_fake_chunk_with_function_call(
        "pick", {"bbox": [-82.0, 26.5, -81.7, 26.8]}, "call-dem"
    )
    turn2_chunk = _make_fake_chunk_with_text(
        "Couldn't load the DEM; trying a different region."
    )
    fake_llm.script([turn1_chunk, turn2_chunk])

    async def _failing_invoke(_ws, _state, name, args):
        raise RuntimeError("DEM upstream 503 — temporary")

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_failing_invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        # MUST NOT raise — the error becomes a function_response payload.
        await agent_server._stream_model_reply(
            sock, state, settings, "Model flood depth at Fort Myers.", "research"
        )

    # The narrative second turn ran — proves the error was fed back, not raised.
    narrative_chunks = [
        json.loads(m) for m in sock.sent if "agent-message-chunk" in m
    ]
    text_seen = "".join(
        c["payload"]["delta"] for c in narrative_chunks if c["payload"].get("delta")
    )
    assert "different region" in text_seen.lower()


@pytest.mark.asyncio
async def test_stream_model_reply_caps_runaway_loop(fake_llm):
    """A model that emits a function_call every turn is fail-stopped at the cap."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    # Dynamic source that ALWAYS emits the same usgs.three_dep.one_3_arcsec call (identical
    # tool+args every round -> the loop watchdog trips on the repeat).
    fake_llm.on_call(
        lambda i, _c: _make_fake_chunk_with_function_call(
            "pick", {"bbox": [0, 0, 1, 1]}, f"call-{i + 1}"
        )
    )

    dispatch_count = 0

    async def _counting_invoke(_ws, _state, name, args):
        nonlocal dispatch_count
        dispatch_count += 1
        return {"ok": True}

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_counting_invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "x", "research"
        )

    # The runaway is fail-stopped FAST. Every round is the SAME
    # tool+args (identical usgs.three_dep.one_3_arcsec), so the LOOP WATCHDOG trips at
    # loop_repeat_n() rounds - well before the MAX_TURN_STEPS cap
    # cap. (A varied-tool runaway hits the step cap instead - next test.)
    from trid3nt_harness.model.guards.runaway_guard import LOOP_REPEAT_N

    assert dispatch_count <= LOOP_REPEAT_N, (
        f"identical-repeat runaway not watchdog-capped: {dispatch_count} "
        f"dispatches vs watchdog threshold {LOOP_REPEAT_N}"
    )
    assert dispatch_count < MAX_TURN_ITERATIONS


# Live-wire narration-segment interleave (one bubble per contiguous
# run of agent text between tool-call rounds).


def _make_fake_chunk_multi_call(calls):
    """A fake turn carrying N function calls (multiple calls in ONE round)."""
    return {
        "tool_calls": [
            {"name": name, "args": args, "call_id": call_id}
            for (name, args, call_id) in calls
        ]
    }


def _agent_chunks(sock):
    """Decode every agent-message-chunk envelope in wire order."""
    return [
        json.loads(m) for m in sock.sent if "agent-message-chunk" in m
    ]


def _segment_ids_in_order(sock):
    """The message_ids of agent-message-chunk frames, first-seen in wire order."""
    seen: list[str] = []
    for c in _agent_chunks(sock):
        mid = c["payload"]["message_id"]
        if mid not in seen:
            seen.append(mid)
    return seen


@pytest.mark.asyncio
async def test_stream_segments_interleave_distinct_message_ids(fake_llm):
    """text -> tool -> text -> tool -> text emits THREE distinct bubble ids, each
    non-terminal segment finalized (done=True) BEFORE its round's tool frames,
    and no id ever receives an empty-only done=True without prior text."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    # Round 1: narrate then call geocode. Round 2: narrate then call publish.
    # Round 3: narrate, no call (terminal). Text + call merge into ONE turn.
    turn1 = {
        "text": "Fetching... ",
        "tool_call": {
            "name": "search",
            "args": {"query": "Fort Myers, FL"},
            "call_id": "call-geo",
        },
    }
    turn2 = {
        "text": "Now publishing... ",
        "tool_call": {
            "name": "generate_chart",
            "args": {"layer_uri": "h-1", "layer_id": "L"},
            "call_id": "call-pub",
        },
    }
    turn3 = _make_fake_chunk_with_text("Done.")
    fake_llm.script([turn1, turn2, turn3])

    # Record the wire length at each dispatch moment so we can prove the tool
    # dispatch lands BETWEEN the surrounding bubbles' frames (the emitter that
    # would emit a real pipeline-state tool card is mocked out here, so we use
    # the dispatch's wire position as the interleave witness).
    dispatch_at_wire_len: list[int] = []

    async def _fake_invoke(_ws, _state, name, args):
        dispatch_at_wire_len.append(len(sock.sent))
        if name == "search":
            return {"bbox": [-82.0, 26.5, -81.7, 26.8]}
        return {"ok": True}

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_fake_invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "Show me Fort Myers protected areas", "research"
        )

    seg_ids = _segment_ids_in_order(sock)
    assert len(seg_ids) == 3, f"expected 3 distinct bubble ids, got {seg_ids}"

    # Each id received >=1 text delta BEFORE its done=True.
    chunks = _agent_chunks(sock)
    for mid in seg_ids:
        frames = [c["payload"] for c in chunks if c["payload"]["message_id"] == mid]
        text_frames = [f for f in frames if f.get("delta") and not f.get("done")]
        done_frames = [f for f in frames if f.get("done")]
        assert text_frames, f"segment {mid} had no text before done=True"
        assert len(done_frames) == 1, f"segment {mid} done=True count != 1"

    # Wire ordering: each NON-terminal segment's done=True precedes the
    # following round's pipeline-state/tool frames. We assert the first two
    # segments are finalized before the final 'Done.' segment opens, and the
    # tool dispatch frames fall between consecutive bubbles. Concretely:
    # the done=True of seg0 must appear in the wire BEFORE the first text
    # delta of seg1, with a pipeline-state (tool card) frame in between.
    wire = sock.sent

    def _done_index(mid):
        for i, m in enumerate(wire):
            if "agent-message-chunk" not in m:
                continue
            p = json.loads(m)["payload"]
            if p["message_id"] == mid and p.get("done"):
                return i
        return -1

    def _first_text_index(mid):
        for i, m in enumerate(wire):
            if "agent-message-chunk" not in m:
                continue
            p = json.loads(m)["payload"]
            if p["message_id"] == mid and p.get("delta") and not p.get("done"):
                return i
        return -1

    # seg0 done < first tool dispatch < seg1 first text. The first dispatch
    # (geocode) happened at wire length dispatch_at_wire_len[0]: every frame
    # before that index was already on the wire, so the dispatch sits strictly
    # AFTER seg0's done=True and strictly BEFORE seg1's first text.
    seg0_done = _done_index(seg_ids[0])
    seg1_text = _first_text_index(seg_ids[1])
    assert 0 <= seg0_done < seg1_text, "seg0 not finalized before seg1 opened"
    first_dispatch_pos = dispatch_at_wire_len[0]
    assert seg0_done < first_dispatch_pos <= seg1_text, (
        "tool dispatch did not interleave between seg0(done) and seg1(text)"
    )
    # And the LAST (terminal) segment carries a done=True too.
    assert _done_index(seg_ids[2]) > seg1_text


@pytest.mark.asyncio
async def test_stream_no_leading_text_before_first_tool_no_empty_bubble(fake_llm):
    """Round 1 = function_call ONLY (no text), round 2 = text. Exactly ONE
    message_id appears across all agent frames (the tool round mints nothing),
    and it carries exactly one done=True."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    fake_llm.script([
        _make_fake_chunk_with_function_call("search", {"query": "x"}, "call-geo"),
        _make_fake_chunk_with_text("Here it is."),
    ])

    async def _fake_invoke(_ws, _state, name, args):
        return {"bbox": [0, 0, 1, 1]}

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_fake_invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "x", "research"
        )

    seg_ids = _segment_ids_in_order(sock)
    assert len(seg_ids) == 1, f"expected exactly 1 bubble, got {seg_ids}"
    done_frames = [
        c for c in _agent_chunks(sock) if c["payload"].get("done")
    ]
    assert len(done_frames) == 1
    # No empty-only done=True for an id that never got text: the single id DID
    # get text ("Here it is."), so this is correct by construction.
    assert done_frames[0]["payload"]["message_id"] == seg_ids[0]


@pytest.mark.asyncio
async def test_stream_multiple_calls_one_round_single_finalize(fake_llm):
    """Round 1 = text + TWO function_calls in ONE generation, round 2 = text.
    Exactly TWO distinct bubbles (one contiguous run each), one done=True per
    id, and BOTH tool dispatches occur between the two bubbles' frames."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    # Text + TWO parallel calls merge into ONE round (a round the server
    # dispatches as a bundle, appending 2 model Contents -- the call-sequenced
    # harness serves round 2 next regardless).
    turn1 = {
        "text": "Fetching both. ",
        "tool_calls": [
            {"name": "search", "args": {"query": "a"}, "call_id": "c1"},
            {"name": "search", "args": {"query": "b"}, "call_id": "c2"},
        ],
    }
    turn2 = _make_fake_chunk_with_text("Both done.")
    fake_llm.script([turn1, turn2])

    dispatch_log: list[str] = []
    dispatch_at_wire_len: list[int] = []

    async def _fake_invoke(_ws, _state, name, args):
        dispatch_log.append(name)
        dispatch_at_wire_len.append(len(sock.sent))
        return {"bbox": [0, 0, 1, 1]}

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_fake_invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "x", "research"
        )

    # Both calls dispatched in the single round.
    assert dispatch_log == ["search", "search"]

    seg_ids = _segment_ids_in_order(sock)
    assert len(seg_ids) == 2, f"expected 2 bubbles (one per run), got {seg_ids}"
    chunks = _agent_chunks(sock)
    for mid in seg_ids:
        done_frames = [
            c for c in chunks
            if c["payload"]["message_id"] == mid and c["payload"].get("done")
        ]
        assert len(done_frames) == 1, f"segment {mid} done=True count != 1"

    # Both pipeline-state(tool) dispatches fall between the two bubbles: after
    # seg0's done=True and before seg1's first text.
    wire = sock.sent

    def _done_index(mid):
        for i, m in enumerate(wire):
            if "agent-message-chunk" not in m:
                continue
            p = json.loads(m)["payload"]
            if p["message_id"] == mid and p.get("done"):
                return i
        return -1

    def _first_text_index(mid):
        for i, m in enumerate(wire):
            if "agent-message-chunk" not in m:
                continue
            p = json.loads(m)["payload"]
            if p["message_id"] == mid and p.get("delta") and not p.get("done"):
                return i
        return -1

    seg0_done = _done_index(seg_ids[0])
    seg1_text = _first_text_index(seg_ids[1])
    assert 0 <= seg0_done < seg1_text
    # Both dispatches happened after seg0's done=True and before seg1's text:
    # the single finalize fired ONCE before the whole round dispatched.
    assert all(
        seg0_done < pos <= seg1_text for pos in dispatch_at_wire_len
    ), "tool dispatches not interleaved between the two bubbles"


# F2: a turn SURVIVES the client WebSocket dropping.
#
# Log 2026-07-09 01:23 (trid3nt-local): the phone's WS died mid-turn; raw
# ``websocket.send`` calls raised ConnectionClosedError INSIDE tool dispatch
# and the raise reached the "model stream failed" handler, which misreported
# a client transport drop as LLM_UNAVAILABLE ("Model generation failed: no
# close frame received or sent") and persisted a terminal-failure card. Fixes
# pinned here: (a) per-turn sends route through ``_session_safe_send`` (never
# raise; the turn runs to completion and its rows persist for the case-open
# replay), (b) the stream-failure handler separates ConnectionClosed (client
# transport, log-only) from genuine model errors (still LLM_UNAVAILABLE).

from websockets.exceptions import ConnectionClosedError


@dataclass
class _DroppableSocket:
    """Socket shim that starts live, then raises ConnectionClosedError on
    every ``send`` once ``dead`` is flipped (the phone walking away)."""

    sent: list[str] = field(default_factory=list)
    dead: bool = False

    async def send(self, msg: str) -> None:
        if self.dead:
            raise ConnectionClosedError(None, None)
        self.sent.append(msg)


def _turn_recorders(agent_server):
    """Recorder fakes for the three failure-surfacing seams."""
    persisted: list[dict] = []
    failure_cards: list[dict] = []
    error_codes: list[str] = []

    async def _fake_persist_chat_turn(state, **kwargs):
        persisted.append(kwargs)

    async def _fake_failure_card(state, **kwargs):
        failure_cards.append(kwargs)

    async def _fake_send_error(_ws, _session_id, code, message, **kwargs):
        error_codes.append(code)

    return (
        persisted,
        failure_cards,
        error_codes,
        patch.object(agent_server, "_persist_chat_turn", _fake_persist_chat_turn),
        patch.object(
            agent_server, "_persist_terminal_failure_card", _fake_failure_card
        ),
        patch.object(agent_server, "_send_error", _fake_send_error),
    )


@pytest.mark.asyncio
async def test_turn_survives_client_ws_close_mid_dispatch(fake_llm):
    """The client socket dies WHILE a tool runs: the tool result still feeds
    back to the model, the closing narration still persists, and neither an
    LLM_UNAVAILABLE error nor a terminal-failure card is produced."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    turn1 = _make_fake_chunk_with_function_call(
        "pick", {"year": "2023"}, "call-lc"
    )
    turn2 = _make_fake_chunk_with_text("Landcover fetched and published.")
    fake_llm.script([turn1, turn2])

    sock = _DroppableSocket()
    dispatch_log: list[tuple[str, dict]] = []

    async def _fake_invoke(_ws, _state, name, args):
        # The phone drops MID-DISPATCH: every send from here on raises.
        sock.dead = True
        dispatch_log.append((name, args))
        return {"status": "ok", "layer_id": "landcover-2023"}

    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b",
    )
    persisted, failure_cards, error_codes, p1, p2, p3 = _turn_recorders(
        agent_server
    )

    with patch.object(
             agent_server, "_invoke_tool_via_emitter", side_effect=_fake_invoke
         ), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]), \
         p1, p2, p3:
        # Must NOT raise despite every post-dispatch send hitting a dead socket.
        await agent_server._stream_model_reply(
            sock, state, settings, "show me landcover", "research"
        )

    # The tool completed and its result fed the SECOND model round.
    assert dispatch_log == [("pick", {"year": "2023"})]
    assert len(fake_llm.calls) == 2, "turn did not run to completion"

    # The closing narration persisted (case-open replay backstop).
    agent_rows = [k for k in persisted if k.get("role") == "agent"]
    assert any(
        "Landcover fetched" in (k.get("content") or "") for k in agent_rows
    ), f"closing narration not persisted: {persisted}"

    # A client transport drop is NOT a model failure.
    assert "LLM_UNAVAILABLE" not in error_codes, error_codes
    assert failure_cards == [], failure_cards


@pytest.mark.asyncio
async def test_client_close_is_not_reported_as_llm_unavailable(fake_llm):
    """Backstop branch: a ConnectionClosed that still escapes into the
    stream-failure handler logs only -- no error envelope, no failure card."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    fake_llm.script([fake_llm.raise_(ConnectionClosedError(None, None))])

    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b",
    )
    persisted, failure_cards, error_codes, p1, p2, p3 = _turn_recorders(
        agent_server
    )

    with patch.object(agent_server, "build_tool_declarations", return_value=[]), \
         p1, p2, p3:
        await agent_server._stream_model_reply(
            _FakeSocket(), state, settings, "hi", "research"
        )

    assert error_codes == [], error_codes
    assert failure_cards == [], failure_cards


@pytest.mark.asyncio
async def test_genuine_model_failure_still_reports_llm_unavailable(fake_llm):
    """Contrast guard: a REAL model error still surfaces LLM_UNAVAILABLE +
    the persisted terminal-failure card (the separation is not overbroad)."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    fake_llm.script([fake_llm.raise_(RuntimeError("bedrock 500"))])

    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b",
    )
    persisted, failure_cards, error_codes, p1, p2, p3 = _turn_recorders(
        agent_server
    )

    with patch.object(agent_server, "build_tool_declarations", return_value=[]), \
         p1, p2, p3:
        await agent_server._stream_model_reply(
            _FakeSocket(), state, settings, "hi", "research"
        )

    assert "LLM_UNAVAILABLE" in error_codes, error_codes
    assert len(failure_cards) == 1, failure_cards
