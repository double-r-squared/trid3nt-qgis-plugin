"""A decline is not an error, and a timeout is not a decline.

A gate answered no is a pipeline step marked cancelled rather than failed and a plain
declined result for the model; the circuit breaker leaves the declined tool's budget alone. A
card nobody answers is a different outcome at that seam."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from trid3nt_contracts import new_ulid
from trid3nt_contracts.ws import ErrorPayload

from trid3nt_harness.model.adapters.adapter import summarize_tool_result
from trid3nt_harness.model.guards.circuit_breaker import ToolCircuitBreaker
from trid3nt_server.server import SessionState
from trid3nt.inputs.review import UserDeclinedError
from trid3nt.tools.meta.set_config.set_config import SettingDeclinedError
from trid3nt_harness.inputs.gate.errors import GateConfirmationTimeoutError


#: The decline, with the tool whose gate raises it and the code it must carry.
DECLINES = [
    ("set_config", SettingDeclinedError, "USER_INPUT_CANCELLED"),
]


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, raw: Any) -> None:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        self.sent.append(json.loads(raw) if isinstance(raw, str) else raw)


async def _dispatch_gate(ws, state, name, error):
    from trid3nt_server.server.dispatch.emitter import _ensure_emitter

    _ensure_emitter(ws, state)

    async def invoke():
        raise error

    return await state.emitter.emit_tool_call(name=name, tool_name=name, invoke=invoke)


async def _decline(tool_name: str) -> tuple[_FakeWS, BaseException]:
    """Dispatch ``tool_name`` and cancel its gate card; return the wire + error."""
    ws, state = _FakeWS(), SessionState(session_id=new_ulid())
    with pytest.raises(UserDeclinedError) as excinfo:
        await _dispatch_gate(ws, state, tool_name, SettingDeclinedError("FILL_DISTANCE_M"))
    return ws, excinfo.value


async def _expire(tool_name: str) -> tuple[_FakeWS, BaseException]:
    """Dispatch ``tool_name`` and answer NOTHING; return the wire + error."""
    ws, state = _FakeWS(), SessionState(session_id=new_ulid())
    with pytest.raises(GateConfirmationTimeoutError) as excinfo:
        await _dispatch_gate(ws, state, tool_name, GateConfirmationTimeoutError("gate", "q", 1.0))
    return ws, excinfo.value


def _expired(tool_name: str) -> tuple[_FakeWS, BaseException]:
    return asyncio.run(_expire(tool_name))


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_a_declined_card_marks_its_step_cancelled(
    tool_name: str, exc_type: type, code: str
) -> None:
    """The tool still gets a step, and that step is cancelled - not failed, and
    not missing."""
    ws, _exc = asyncio.run(_decline(tool_name))
    states = [e for e in ws.sent if e["type"] == "pipeline-state"]
    assert states, f"{tool_name} declined without minting a step"
    steps = states[-1]["payload"]["steps"]
    mine = [s for s in steps if s["tool_name"] == tool_name]
    assert mine, steps
    assert mine[-1]["state"] == "cancelled", mine[-1]
    assert not any(s["state"] == "failed" for s in steps), steps


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_the_model_reads_a_declined_result_not_an_error(
    tool_name: str, exc_type: type, code: str
) -> None:
    """The model's tool result says the user declined, names the card and what it
    asked, and tells the model not to apologise for a failure."""
    _ws, exc = asyncio.run(_decline(tool_name))
    summary = summarize_tool_result(tool_name, None, error=exc)
    assert summary["status"] == "declined"
    assert summary["error_code"] == code
    assert summary["retryable"] is False
    assert "declined" in summary["message"]
    assert "not an error" in summary["message"]
    # The card is named, so the model can say WHICH decision it is acknowledging.
    assert exc.decline_note in summary["message"]
    # Nothing here reads as a tool that broke.
    assert summary["status"] != "error" and "error_type" not in summary


def test_a_decline_does_not_consume_the_tools_retry_budget() -> None:
    """The breaker counts tool faults. A user's decline is not one, so a tool
    declined past the threshold is still dispatchable."""
    breaker = ToolCircuitBreaker(threshold=2, cooldown_s=600.0)
    for _ in range(5):
        breaker.record_failure("set_config", SettingDeclinedError("FILL_DISTANCE_M"))
    assert breaker.is_tripped("set_config") is False


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_an_unanswered_card_carries_the_timeout_code_not_the_decline_code(
    tool_name: str, exc_type: type, code: str
) -> None:
    """Nobody answered, so the raised error says CONFIRMATION_TIMEOUT - never the
    gate's cancel code."""
    _ws, exc = _expired(tool_name)
    assert exc.error_code != code
    assert isinstance(exc, GateConfirmationTimeoutError)
    assert not isinstance(exc, UserDeclinedError)
    assert exc.error_code == "CONFIRMATION_TIMEOUT"
    assert ErrorPayload(error_code="CONFIRMATION_TIMEOUT", message="x")


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_an_unanswered_card_fails_its_step_where_a_decline_cancels_it(
    tool_name: str, exc_type: type, code: str
) -> None:
    """The tool still gets a step; an expired card FAILS it, which is the state a
    decline never uses."""
    ws, _exc = _expired(tool_name)
    states = [e for e in ws.sent if e["type"] == "pipeline-state"]
    assert states, f"{tool_name} expired without minting a step"
    steps = states[-1]["payload"]["steps"]
    mine = [s for s in steps if s["tool_name"] == tool_name]
    assert mine, steps
    assert mine[-1]["state"] == "failed", mine[-1]
    assert not any(s["state"] == "cancelled" for s in steps), steps


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_the_model_reads_an_unanswered_card_not_a_decline(
    tool_name: str, exc_type: type, code: str
) -> None:
    """The model's tool result says the card went unanswered and never says the
    user declined, so a deadline is not narrated as a decision."""
    _ws, exc = _expired(tool_name)
    summary = summarize_tool_result(tool_name, None, error=exc)
    assert summary["status"] == "error"
    assert summary["error_code"] == "CONFIRMATION_TIMEOUT"
    assert summary["retryable"] is False
    assert "unanswered" in summary["message"]
    assert "declin" not in summary["message"].lower()
    # And the decline's own narration is the one it never borrows.
    declined = summarize_tool_result(tool_name, None, error=exc_type("FILL_DISTANCE_M"))
    assert summary["message"] != declined["message"]
    assert declined["status"] == "declined"
