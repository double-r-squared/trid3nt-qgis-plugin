"""Structured error feedback, so the model can retry or narrate honestly.

When a dispatch raises, the ``function_response`` carries ``{status, error_code,
message, retryable}`` sourced from the tool's own typed exception, with a
conservative classification for an untyped one - a programmer error is not
retryable, a network error is. The legacy ``error`` string stays as an alias."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest

from trid3nt_harness.model.adapters.model_selection import ModelSettings
from trid3nt_harness.model.adapters.adapter import (
    FunctionCallEvent,
    TextDeltaEvent,
    _classify_error,
    summarize_tool_result,
)
from trid3nt.settings import entry
from trid3nt_contracts import new_ulid





#: The step cap a turn takes by default: the MAX_TURN_STEPS dictionary default.
MAX_TURN_ITERATIONS = entry("MAX_TURN_STEPS").engine_default


def test_summarize_tool_result_error_carries_structured_fields():
    """Error path now emits {status, error_code, message, retryable, error_type}."""
    err = RuntimeError("dem fetch upstream 503")
    summary = summarize_tool_result("usgs.three_dep.one_3_arcsec", None, error=err)
    assert summary["status"] == "error"
    assert summary["error_code"] == "RUNTIMEERROR"  # fallback from class name
    assert summary["message"] == "dem fetch upstream 503"
    assert summary["retryable"] is True  # RuntimeError defaults to retryable
    assert summary["error_type"] == "RuntimeError"
    assert "error" not in summary


def test_summarize_tool_result_error_harvests_typed_attributes():
    """A typed tool exception's ``error_code`` and ``retryable`` are harvested.

    Every tool's exception base class declares both as class attributes, and the
    function_response surfaces the retry signal the tool already knew."""

    class NFHLBboxError(RuntimeError):
        error_code = "NFHL_BBOX_INVALID"
        retryable = False

    err = NFHLBboxError("bbox out of range")
    summary = summarize_tool_result("fema.nfhl.flood_hazard_zones", None, error=err)
    assert summary["status"] == "error"
    assert summary["error_code"] == "NFHL_BBOX_INVALID"
    assert summary["retryable"] is False
    assert summary["message"] == "bbox out of range"
    assert summary["error_type"] == "NFHLBboxError"


def test_summarize_tool_result_error_typed_upstream_is_retryable():
    """An upstream-flavor typed exception flags retryable=True."""

    class NFHLUpstreamError(RuntimeError):
        error_code = "NFHL_UPSTREAM_ERROR"
        retryable = True

    err = NFHLUpstreamError("NFHL ArcGIS REST 503")
    summary = summarize_tool_result("fema.nfhl.flood_hazard_zones", None, error=err)
    assert summary["error_code"] == "NFHL_UPSTREAM_ERROR"
    assert summary["retryable"] is True




def test_classify_error_value_error_not_retryable():
    """ValueError = bad args = not retryable (the model must change something)."""
    code, retryable = _classify_error(ValueError("invalid bbox shape"))
    assert code == "VALUEERROR"
    assert retryable is False


def test_classify_error_type_error_not_retryable():
    """TypeError = wrong kwargs = not retryable in the strict sense."""
    code, retryable = _classify_error(TypeError("unexpected keyword 'run_name'"))
    assert retryable is False


def test_classify_error_key_attribute_not_retryable():
    """KeyError / AttributeError = programmer error = not retryable."""
    assert _classify_error(KeyError("missing"))[1] is False
    assert _classify_error(AttributeError("no attr"))[1] is False


def test_classify_error_timeout_retryable():
    """asyncio.TimeoutError + TimeoutError = transient = retryable."""
    assert _classify_error(asyncio.TimeoutError())[1] is True
    assert _classify_error(TimeoutError("timed out"))[1] is True


def test_classify_error_connection_retryable():
    """ConnectionError / OSError = network blip = retryable."""
    assert _classify_error(ConnectionError("conn refused"))[1] is True
    assert _classify_error(OSError("upstream"))[1] is True


def test_classify_error_runtime_error_retryable():
    """RuntimeError = unknown but probably transient = retryable."""
    assert _classify_error(RuntimeError("generic"))[1] is True


def test_classify_error_typed_overrides_heuristic():
    """A typed ValueError-subclass that declares retryable=True wins."""

    class TimeoutishValueError(ValueError):
        error_code = "TIMEOUT_VIA_VALUE_ERROR"
        retryable = True

    code, retryable = _classify_error(TimeoutishValueError("transient"))
    assert code == "TIMEOUT_VIA_VALUE_ERROR"
    assert retryable is True




def test_error_summary_is_json_serializable():
    """The error dict must round-trip through json.dumps without raising."""
    err = RuntimeError("a" * 1000)
    summary = summarize_tool_result("usgs.three_dep.one_3_arcsec", None, error=err)
    encoded = json.dumps(summary)
    decoded = json.loads(encoded)
    assert decoded["status"] == "error"
    assert decoded["retryable"] in (True, False)
    # A message inside the result budget is read whole.
    assert decoded["message"] == "a" * 1000


def test_an_error_past_the_result_budget_is_cut_to_it(user_settings):
    user_settings(TOOL_RESULT_CHARS=1000)
    summary = summarize_tool_result("usgs.three_dep.one_3_arcsec", None, error=RuntimeError("a" * 5000))
    assert len(json.dumps(summary)) <= 1000
    assert summary["message"].endswith("[cut to the result budget]")


def test_a_returned_refusal_reaches_the_model_as_an_error_whole():
    """A template's fill refusal is returned, not raised; it reads as an error, every word kept."""
    sentence = "spill_duration_s is outside the declared range. " * 20
    summary = summarize_tool_result("telemac_dye_release", {
        "status": "error", "error_code": "GATE_INPUT_REQUIRED", "error_message": sentence})
    assert summary["status"] == "error"
    assert summary["error_code"] == "GATE_INPUT_REQUIRED"
    assert summary["error_message"] == sentence




def _make_fake_chunk_with_function_call(name: str, args: dict, call_id: str = "c1"):
    """A fake turn (scripted-provider dict) emitting ONE function call."""
    return {"tool_call": {"name": name, "args": args, "call_id": call_id}}


def _make_fake_chunk_with_text(text: str):
    """A fake turn (scripted-provider dict) emitting one narration delta."""
    return {"text": text}


@dataclass
class _FakeSocket:
    sent: list[str] = field(default_factory=list)

    async def send(self, msg: str) -> None:  # noqa: D401 — protocol shim
        self.sent.append(msg)


@pytest.mark.asyncio
async def test_stream_model_reply_retry_after_recoverable_failure(fake_llm):
    """First dispatch fails with ``retryable=True``, the second succeeds.

    The model reads the structured code, retries with different args, and the loop
    terminates with a narrative turn."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState

    # Turn 1: the model calls usgs.three_dep.one_3_arcsec with a (made-up) bbox.
    # Turn 2: the model sees the upstream error + retryable=True; retries.
    # Turn 3: the model narrates success.
    turn1_chunk = _make_fake_chunk_with_function_call(
        "usgs.three_dep.one_3_arcsec", {"bbox": [-82.0, 26.5, -81.7, 26.8]}, "call-dem-1"
    )
    turn2_chunk = _make_fake_chunk_with_function_call(
        "usgs.three_dep.one_3_arcsec", {"bbox": [-82.1, 26.4, -81.6, 26.9]}, "call-dem-2"
    )
    turn3_chunk = _make_fake_chunk_with_text(
        "Retrieved the DEM on the second attempt; max elevation 12 m."
    )
    fake_llm.script([turn1_chunk, turn2_chunk, turn3_chunk])

    dispatch_log: list[tuple[str, dict]] = []
    attempt_counter = {"n": 0}

    async def _flaky_invoke(_ws, _state, name, args):
        attempt_counter["n"] += 1
        dispatch_log.append((name, args))
        if attempt_counter["n"] == 1:
            # First dispatch raises an UPSTREAM_API_ERROR-shaped exception.
            class DEMUpstreamError(RuntimeError):
                error_code = "DEM_UPSTREAM_ERROR"
                retryable = True

            raise DEMUpstreamError("DEM upstream 503 (temporary)")
        # Second dispatch returns a payload.
        return {
            "wms_url": "https://qgis.example.com/wms?LAYERS=dem-fortmyers",
            "layer_id": "dem-fortmyers",
            "metrics": {"max_elevation_m": 12.0},
        }

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_flaky_invoke), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "Get me the DEM for Fort Myers", "research"
        )

    # The function_response appended after the failing dispatch -- the
    # structured-error shape the model must see -- rebuilt from the recorded
    # per-turn contents.
    contents_per_turn: list[list[Any]] = [
        [
            (
                c.role,
                [
                    ("text", p.text) if p.text
                    else ("function_call", p.call.name) if p.call
                    else ("function_response", p.response.name, p.response.result)
                    if p.response
                    else ("unknown", None)
                    for p in c.parts
                ],
            )
            for c in call["contents"]
        ]
        for call in fake_llm.calls
    ]

    # Both dispatches happened — the retry actually ran.
    assert len(dispatch_log) == 2
    assert dispatch_log[0][0] == "usgs.three_dep.one_3_arcsec"
    assert dispatch_log[1][0] == "usgs.three_dep.one_3_arcsec"
    # Second call's args were not identical to first (the model chose to vary).
    assert dispatch_log[0][1] != dispatch_log[1][1]

    # Turn 2 carried the function_response with the structured error so
    # the model saw it before deciding to retry.
    turn2_parts = [
        p for (_role, parts) in contents_per_turn[1] for p in parts
    ]
    fn_responses = [p for p in turn2_parts if p[0] == "function_response"]
    assert fn_responses, f"turn 2 missing function_response: {contents_per_turn[1]}"
    fn_resp_payload = fn_responses[0][2]
    assert fn_resp_payload["status"] == "error"
    assert fn_resp_payload["error_code"] == "DEM_UPSTREAM_ERROR"
    assert fn_resp_payload["retryable"] is True
    assert "503" in fn_resp_payload["message"]

    # The narrative turn ran (loop terminated cleanly).
    narrative_chunks = [
        json.loads(m) for m in sock.sent if "agent-message-chunk" in m
    ]
    text_seen = "".join(
        c["payload"]["delta"] for c in narrative_chunks if c["payload"].get("delta")
    )
    assert "second attempt" in text_seen.lower()




@pytest.mark.asyncio
async def test_stream_model_reply_failed_retry_caps_at_max_iterations(fake_llm):
    """A tool that always raises and a model that always retries still stops.

    Dispatches to the actual tool are bounded by the circuit breaker's threshold and
    the loop by its iteration cap, whichever comes first."""
    from trid3nt_server import server as agent_server
    from trid3nt_server.server import SessionState
    from trid3nt_harness.model.guards.circuit_breaker import ToolCircuitBreaker

    # Every round retries usgs.three_dep.one_3_arcsec with a slightly different arg (so the
    # loop-repeat watchdog does not short-circuit before MAX_TURN_ITERATIONS
    # / the breaker threshold caps it).
    fake_llm.on_call(
        lambda i, _c: _make_fake_chunk_with_function_call(
            "usgs.three_dep.one_3_arcsec", {"bbox": [0, 0, 1, 1], "attempt": i + 1}, f"call-{i + 1}"
        )
    )

    dispatch_count = {"n": 0}

    async def _always_fail(_ws, _state, name, args):
        dispatch_count["n"] += 1
        raise RuntimeError("upstream 503")

    sock = _FakeSocket()
    state = SessionState(session_id=new_ulid())
    settings = ModelSettings(
        model="qwen3:8b"
    )

    with patch.object(agent_server, "_invoke_tool_via_emitter", side_effect=_always_fail), \
         patch.object(agent_server, "build_tool_declarations", return_value=[]):
        await agent_server._stream_model_reply(
            sock, state, settings, "x", "research"
        )

    # The circuit breaker caps real dispatches at its threshold (default 3);
    # additional model turns that keep calling usgs.three_dep.one_3_arcsec are short-circuited.
    # Importantly: the loop must terminate (no infinite loop).
    threshold = state.circuit_breaker.threshold
    assert dispatch_count["n"] <= threshold, (
        f"Dispatches exceeded circuit-breaker threshold: "
        f"{dispatch_count['n']} dispatches vs threshold {threshold}. "
        "This indicates the breaker did not trip correctly."
    )
    assert dispatch_count["n"] > 0, "Expected at least one dispatch before breaker trip"




def test_summarize_tool_result_error_says_its_text_once():
    """The text is the ``message``; it is not sent twice under a second key."""
    err = RuntimeError("upstream 503 - temporary")
    summary = summarize_tool_result("usgs.three_dep.one_3_arcsec", None, error=err)
    assert "error" not in summary
    assert summary["error_type"] == "RuntimeError"
    # New structured fields also present.
    assert "error_code" in summary
    assert "retryable" in summary
    assert "message" in summary
