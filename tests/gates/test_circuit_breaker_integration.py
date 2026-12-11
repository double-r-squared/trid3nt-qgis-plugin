"""The circuit breaker over the full wire path.

A tool failing to threshold trips the per-session breaker; the next attempt is
short-circuited before ``_invoke_tool_via_emitter`` runs and its
function_response carries CIRCUIT_BREAKER_TRIPPED with ``retryable=False``; a
success after cooldown resets the counter. Breakers are per ``SessionState``."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest

from trid3nt_harness.model.adapters.model_selection import ModelSettings
from trid3nt_harness.model.adapters.adapter import (
    summarize_tool_result,
)
from trid3nt.settings import entry
from trid3nt_harness.model.guards.circuit_breaker import CircuitBreakerError, ToolCircuitBreaker
from trid3nt_server.server import SessionState
from trid3nt_contracts import new_ulid





#: The step cap a turn takes by default: the MAX_TURN_STEPS dictionary default.
MAX_TURN_ITERATIONS = entry("MAX_TURN_STEPS").engine_default


@dataclass
class _FakeSocket:
    sent: list = field(default_factory=list)

    async def send(self, msg: str) -> None:
        try:
            self.sent.append(json.loads(msg))
        except (json.JSONDecodeError, TypeError):
            self.sent.append(msg)


def _make_fake_chunk_with_function_call(name: str, args: dict, call_id: str):
    """A fake turn (scripted-provider dict) emitting ONE function call."""
    return {"tool_call": {"name": name, "args": args, "call_id": call_id}}


def _make_fake_chunk_with_text(text: str):
    """A fake turn (scripted-provider dict) emitting one narration delta."""
    return {"text": text}


def _contents_snapshot(fake_llm):
    """Rebuild the per-turn (role, parts) view the retired ``_capture_stream``
    produced -- now from the recorded fake-provider calls. function_response
    parts carry their full response dict so CIRCUIT_BREAKER_TRIPPED is visible.
    """
    snapshots: list[list] = []
    for call in fake_llm.calls:
        snapshot = []
        for c in call["contents"]:
            parts_repr = []
            for p in c.parts:
                if p.text:
                    parts_repr.append(("text", p.text))
                elif p.call:
                    parts_repr.append(("function_call", p.call.name))
                elif p.response:
                    parts_repr.append((
                        "function_response",
                        p.response.name,
                        p.response.result,
                    ))
                else:
                    parts_repr.append(("unknown", None))
            snapshot.append((c.role, parts_repr))
        snapshots.append(snapshot)
    return snapshots




@pytest.mark.asyncio
async def test_circuit_breaker_trips_on_third_failure_and_short_circuits_fourth(fake_llm):
    """Three consecutive failures trip the breaker; the fourth call short-circuits.

    The interception happens BEFORE the real dispatch, and the function_response the
    model gets carries CIRCUIT_BREAKER_TRIPPED with ``retryable=False``."""
    from trid3nt_server import server as agent_server

    invoke_call_count = {"n": 0}

    # Every round requests usgs.three_dep.one_3_arcsec (identical tool+args -> the loop watchdog
    # eventually fail-stops the runaway after the breaker has tripped).
    fake_llm.on_call(
        lambda i, _c: _make_fake_chunk_with_function_call(
            "usgs.three_dep.one_3_arcsec", {"bbox": [0, 0, 1, 1]}, f"call-{i}"
        )
    )

    # The real _invoke_tool_via_emitter fails on the first 3 calls; would
    # succeed on the 4th — but the breaker should prevent the 4th from ever
    # reaching this mock.
    async def _invoke_stub(_ws, _state, name, args):
        invoke_call_count["n"] += 1
        if invoke_call_count["n"] <= 3:
            class UpstreamError(RuntimeError):
                error_code = "DEM_UPSTREAM_ERROR"
                retryable = True
            raise UpstreamError("upstream 503")
        # Should never reach here — breaker should have short-circuited.
        return {"wms_url": "http://example.com", "layer_id": "dem-x"}

    # Use threshold=3 (default) and a long cooldown so the breaker stays open.
    state = SessionState(session_id=new_ulid())
    state.circuit_breaker = ToolCircuitBreaker(threshold=3, cooldown_s=3600.0)
    settings = ModelSettings(
        model="qwen3:8b"
    )
    sock = _FakeSocket()

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_invoke_stub), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "Get me the DEM for Fort Myers", "research"
        )

    # _invoke_tool_via_emitter must have been called exactly 3 times.
    assert invoke_call_count["n"] == 3, (
        f"Expected exactly 3 real invocations before breaker tripped; "
        f"got {invoke_call_count['n']}"
    )

    # Inspect the function_responses fed back across turns for the
    # CIRCUIT_BREAKER_TRIPPED envelope (the 4th call's short-circuit).
    contents_per_turn = _contents_snapshot(fake_llm)
    cb_responses = []
    for turn_contents in contents_per_turn:
        for (_role, parts) in turn_contents:
            for part in parts:
                if part[0] == "function_response":
                    resp = part[2]
                    if isinstance(resp, dict) and resp.get("error_code") == "CIRCUIT_BREAKER_TRIPPED":
                        cb_responses.append(resp)

    assert cb_responses, (
        f"Expected a function_response with CIRCUIT_BREAKER_TRIPPED; "
        f"found none. turns inspected: {len(contents_per_turn)}"
    )
    resp = cb_responses[0]
    assert resp["status"] == "error"
    assert resp["retryable"] is False




def test_summarize_circuit_breaker_error_emits_wave49_envelope():
    """``summarize_tool_result`` emits the typed envelope for CircuitBreakerError."""
    err = CircuitBreakerError("usgs.three_dep.one_3_arcsec", 55.0)
    summary = summarize_tool_result("usgs.three_dep.one_3_arcsec", None, error=err)
    assert summary["status"] == "error"
    assert summary["error_code"] == "CIRCUIT_BREAKER_TRIPPED"
    assert summary["retryable"] is False
    assert summary["error_type"] == "CircuitBreakerError"
    assert "usgs.three_dep.one_3_arcsec" in summary["message"]
    # Legacy alias preserved.
    assert "error" not in summary


def test_summarize_circuit_breaker_error_is_json_serializable():
    """The circuit-breaker error summary round-trips through JSON without raising."""
    err = CircuitBreakerError("fetch_stac", 12.0)
    summary = summarize_tool_result("fetch_stac", None, error=err)
    encoded = json.dumps(summary)
    decoded = json.loads(encoded)
    assert decoded["error_code"] == "CIRCUIT_BREAKER_TRIPPED"




def test_circuit_breaker_success_after_auto_close_resets_counter():
    """After cooldown expiry, record_success resets counter to clean slate."""
    cb = ToolCircuitBreaker(threshold=2, cooldown_s=0.05)
    cb.record_failure("usgs.three_dep.one_3_arcsec")
    cb.record_failure("usgs.three_dep.one_3_arcsec")
    assert cb.is_tripped("usgs.three_dep.one_3_arcsec") is True

    # Wait for cooldown to expire.
    time.sleep(0.1)
    assert cb.is_tripped("usgs.three_dep.one_3_arcsec") is False

    # Success should be a clean reset.
    cb.record_success("usgs.three_dep.one_3_arcsec")
    assert cb._consecutive_failures.get("usgs.three_dep.one_3_arcsec", 0) == 0
    assert cb._cooldown_until.get("usgs.three_dep.one_3_arcsec") is None




def test_circuit_breaker_is_per_session():
    """Two SessionState instances have independent circuit breakers."""
    state_a = SessionState(session_id=new_ulid())
    state_b = SessionState(session_id=new_ulid())

    # Trip the breaker in session A.
    for _ in range(3):
        state_a.circuit_breaker.record_failure("usgs.three_dep.one_3_arcsec")

    assert state_a.circuit_breaker.is_tripped("usgs.three_dep.one_3_arcsec") is True
    # Session B is completely clean.
    assert state_b.circuit_breaker.is_tripped("usgs.three_dep.one_3_arcsec") is False


# Oklahoma-tornado bug: arg errors through the full server path
# must NOT trip the breaker — so the model can self-correct and retry.


@pytest.mark.asyncio
async def test_arg_errors_through_server_do_not_trip_breaker(fake_llm):
    """Many CLIENT / arg failures through the dispatch leave the breaker CLOSED.

    A burst of bad-arg calls must not open a cooldown that then blocks the
    corrected-args retry."""
    from trid3nt_server import server as agent_server

    class _ArgError(RuntimeError):
        error_code = "STORM_EVENTS_ARG_INVALID"
        retryable = False  # deterministic client/arg fault

    invoke_count = {"n": 0}

    # The model keeps trying the same tool with a bad arg; on the LAST turn it
    # would succeed (corrected args) — proving the breaker never blocked it.
    N_BAD = 6

    def _next_turn(_i, _c):
        if invoke_count["n"] < N_BAD + 1:
            return _make_fake_chunk_with_function_call(
                "noaa.ncei.storm_events",
                {"year": 2013, "state": "Oklahoma"},
                f"call-{invoke_count['n']}",
            )
        return _make_fake_chunk_with_text("Done — added the tornado layer.")

    fake_llm.on_call(_next_turn)

    async def _invoke_stub(_ws, _state, name, args):
        invoke_count["n"] += 1
        # First N_BAD calls raise an arg error; the (N_BAD+1)th succeeds.
        if invoke_count["n"] <= N_BAD:
            raise _ArgError(f"unrecognized US state {args.get('state')!r}")
        return {"layer_id": "storm-events-2013-ok", "uri": "gs://x/ok.fgb"}

    state = SessionState(session_id=new_ulid())
    # Default threshold (3) — well below N_BAD, so the OLD behaviour would have
    # tripped after 3 arg errors and blocked everything after.
    state.circuit_breaker = ToolCircuitBreaker(threshold=3, cooldown_s=3600.0)
    settings = ModelSettings(
        model="qwen3:8b"
    )
    sock = _FakeSocket()

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_invoke_stub), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings,
            "show me historical tornado touchdowns in Oklahoma since 2000",
            "research",
        )

    # The breaker must NEVER have tripped despite N_BAD > threshold arg errors.
    assert state.circuit_breaker.is_tripped("noaa.ncei.storm_events") is False
    assert state.circuit_breaker._consecutive_failures.get(
        "noaa.ncei.storm_events", 0
    ) == 0, "arg errors must not load the trip counter"
    # The corrected call (N_BAD+1) was reached — the breaker never blocked it.
    assert invoke_count["n"] >= N_BAD + 1, (
        f"corrected retry was blocked; only {invoke_count['n']} invocations "
        f"(expected at least {N_BAD + 1})"
    )




@pytest.mark.asyncio
async def test_circuit_breaker_error_not_counted_as_additional_failure(fake_llm):
    """A ``CircuitBreakerError`` does not increment the failure counter again.

    The cooldown deadline is set once at trip time; recording the refusal as a
    failure would keep extending it on every subsequent call."""
    from trid3nt_server import server as agent_server

    # Manually trip the breaker with exactly threshold failures.
    state = SessionState(session_id=new_ulid())
    threshold = state.circuit_breaker.threshold
    for _ in range(threshold):
        state.circuit_breaker.record_failure("usgs.three_dep.one_3_arcsec")
    assert state.circuit_breaker.is_tripped("usgs.three_dep.one_3_arcsec") is True

    # Record the original deadline.
    deadline_before = state.circuit_breaker._cooldown_until.get("usgs.three_dep.one_3_arcsec")

    # Two more turns where the model keeps trying usgs.three_dep.one_3_arcsec, both short-circuited.
    invoked = {"n": 0}

    # Rounds 0,1 request usgs.three_dep.one_3_arcsec (short-circuited); round 2 narrates.
    fake_llm.on_call(
        lambda i, _c: _make_fake_chunk_with_function_call(
            "usgs.three_dep.one_3_arcsec", {"bbox": [0, 0, 1, 1]}, f"call-{i + 1}"
        )
        if i < 2
        else _make_fake_chunk_with_text("The DEM service is unavailable.")
    )

    async def _real_invoke(_ws, _state, name, args):
        invoked["n"] += 1
        return {"wms_url": "http://example.com"}

    sock = _FakeSocket()
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_real_invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "Get DEM", "research"
        )

    # The real _invoke_tool_via_emitter should never have been called (breaker tripped).
    assert invoked["n"] == 0, (
        f"Circuit breaker should have prevented all invocations; got {invoked['n']}"
    )

    # The deadline should be unchanged (no extra record_failure calls that would
    # normally reset it to a later time... but since record_failure returns
    # early when already tripped, the deadline is preserved as-is).
    deadline_after = state.circuit_breaker._cooldown_until.get("usgs.three_dep.one_3_arcsec")
    assert deadline_before == deadline_after, (
        "Deadline was mutated by extra record_failure calls on already-tripped breaker"
    )
