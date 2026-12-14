"""A decline is not an error, and a timeout is not a decline.

The ``PyQGIS`` code approval answers a no with ITS OWN wire code, a
pipeline step marked cancelled rather than failed, and a plain declined result
for the model; the circuit breaker leaves the declined tool's budget alone. A
card nobody answers is a different outcome at that seam."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from trid3nt_contracts import new_ulid
from trid3nt_contracts.gate import GateAnswerPayload
from trid3nt_contracts.ws import ErrorPayload

from trid3nt_harness.model.adapters.adapter import summarize_tool_result
from trid3nt_harness.model.guards.circuit_breaker import ToolCircuitBreaker
from trid3nt_harness.inputs.gate.pending import _PENDING_CONFIRMATIONS
from trid3nt_server.server import SessionState
from trid3nt_harness.inputs.gate.errors import (
    CodeExecConfirmationCancelledError,
    GateConfirmationTimeoutError,
    UserDeclinedError,
)


#: The decline, with the tool whose gate raises it and the code it must carry.
DECLINES = [
    ("PyQGIS", CodeExecConfirmationCancelledError, "CODE_EXEC_CANCELLED"),
]

#: Params that reach the tool's gate without touching the network: the gate answers before any tool body runs.
PARAMS: dict[str, dict] = {
    "PyQGIS": {"code": "result = 1 + 1", "rationale": "proof"},
}


@pytest.fixture(autouse=True)
def _cap_gate_waits(monkeypatch) -> None:
    monkeypatch.setattr("trid3nt_harness.inputs.gate.confirm.GATE_WAIT_CAP_S", 5)


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, raw: Any) -> None:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        self.sent.append(json.loads(raw) if isinstance(raw, str) else raw)


async def _cancel_the_card() -> None:
    """Answer the one pending gate card with a cancel, once it registers."""
    for _ in range(400):
        if _PENDING_CONFIRMATIONS:
            break
        await asyncio.sleep(0.005)
    wid = next(iter(_PENDING_CONFIRMATIONS))
    _PENDING_CONFIRMATIONS[wid][1].set_result(
        GateAnswerPayload(gate_id=wid, answer="no")
    )


async def _dispatch_gate(ws, state, name):
    from trid3nt.qgis import pyqgis
    from trid3nt_server.server.dispatch.emitter import _ensure_emitter

    params = dict(PARAMS[name])
    _ensure_emitter(ws, state)
    return await state.emitter.emit_tool_call(name=name, tool_name=name, invoke=lambda: pyqgis(**params))


async def _decline(tool_name: str) -> tuple[_FakeWS, BaseException]:
    """Dispatch ``tool_name`` and cancel its gate card; return the wire + error."""
    ws, state = _FakeWS(), SessionState(session_id=new_ulid())
    canceller = asyncio.create_task(_cancel_the_card())
    try:
        with pytest.raises(UserDeclinedError) as excinfo:
            await _dispatch_gate(ws, state, tool_name)
    finally:
        await canceller
    return ws, excinfo.value


async def _expire(tool_name: str) -> tuple[_FakeWS, BaseException]:
    """Dispatch ``tool_name`` and answer NOTHING; return the wire + error."""
    ws, state = _FakeWS(), SessionState(session_id=new_ulid())
    with pytest.raises(GateConfirmationTimeoutError) as excinfo:
        await _dispatch_gate(ws, state, tool_name)
    assert not _PENDING_CONFIRMATIONS, "an expired card left its future registered"
    return ws, excinfo.value


def _expired(tool_name: str, monkeypatch) -> tuple[_FakeWS, BaseException]:
    """``_expire`` with both deadline knobs tightened - the code-approval card
    reads its own, the shared cap bounds the wait."""
    monkeypatch.setattr("trid3nt_harness.inputs.gate.confirm.GATE_WAIT_CAP_S", 0.2)
    from trid3nt.settings import reader

    reader.user_file().write_text('{"CODE_EXEC_APPROVAL_TIMEOUT_S": 0.2}')
    return asyncio.run(_expire(tool_name))


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_a_decline_reaches_the_wire_with_its_own_code(
    tool_name: str, exc_type: type, code: str
) -> None:
    """The gate's error envelope carries the gate's OWN code, never a generic
    cancellation and never INTERNAL_ERROR."""
    ws, exc = asyncio.run(_decline(tool_name))
    assert isinstance(exc, exc_type) and exc.error_code == code
    errors = [e for e in ws.sent if e["type"] == "error"]
    assert errors, f"{tool_name} declined without an error envelope"
    assert errors[-1]["payload"]["error_code"] == code
    # The wire's code list is CLOSED, so the envelope only validates because the
    # code is a member of it.
    assert ErrorPayload(error_code=code, message="x").error_code == code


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
        breaker.record_failure("PyQGIS", CodeExecConfirmationCancelledError("01TESTCXID"))
    assert breaker.is_tripped("PyQGIS") is False


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_an_unanswered_card_carries_the_timeout_code_not_the_decline_code(
    tool_name: str, exc_type: type, code: str, monkeypatch
) -> None:
    """Nobody answered, so the wire and the raised error both say
    CONFIRMATION_TIMEOUT - never the gate's cancel code."""
    ws, exc = _expired(tool_name, monkeypatch)
    assert isinstance(exc, GateConfirmationTimeoutError)
    assert not isinstance(exc, UserDeclinedError)
    assert exc.error_code == "CONFIRMATION_TIMEOUT"
    errors = [e for e in ws.sent if e["type"] == "error"]
    assert errors, f"{tool_name} expired without an error envelope"
    assert errors[-1]["payload"]["error_code"] == "CONFIRMATION_TIMEOUT"
    assert not any(e["payload"]["error_code"] == code for e in errors)
    assert ErrorPayload(error_code="CONFIRMATION_TIMEOUT", message="x")


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_an_unanswered_card_fails_its_step_where_a_decline_cancels_it(
    tool_name: str, exc_type: type, code: str, monkeypatch
) -> None:
    """The tool still gets a step; an expired card FAILS it, which is the state a
    decline never uses."""
    ws, _exc = _expired(tool_name, monkeypatch)
    states = [e for e in ws.sent if e["type"] == "pipeline-state"]
    assert states, f"{tool_name} expired without minting a step"
    steps = states[-1]["payload"]["steps"]
    mine = [s for s in steps if s["tool_name"] == tool_name]
    assert mine, steps
    assert mine[-1]["state"] == "failed", mine[-1]
    assert not any(s["state"] == "cancelled" for s in steps), steps


@pytest.mark.parametrize("tool_name,exc_type,code", DECLINES)
def test_the_model_reads_an_unanswered_card_not_a_decline(
    tool_name: str, exc_type: type, code: str, monkeypatch
) -> None:
    """The model's tool result says the card went unanswered and never says the
    user declined, so a deadline is not narrated as a decision."""
    _ws, exc = _expired(tool_name, monkeypatch)
    summary = summarize_tool_result(tool_name, None, error=exc)
    assert summary["status"] == "error"
    assert summary["error_code"] == "CONFIRMATION_TIMEOUT"
    assert summary["retryable"] is False
    assert "unanswered" in summary["message"]
    assert "declin" not in summary["message"].lower()
    # And the decline's own narration is the one it never borrows.
    declined = summarize_tool_result(tool_name, None, error=exc_type(tool_name))
    assert summary["message"] != declined["message"]
    assert declined["status"] == "declined"
