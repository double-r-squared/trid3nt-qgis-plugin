"""The daemon's host for a gate: a gate-request goes out on the turn's emitter and the turn parks until the answer."""

from __future__ import annotations

import asyncio

import pytest

from trid3nt.errors import DeclarationError
from trid3nt.inputs import review
from trid3nt.render import emission as pe
from trid3nt_contracts.gate import GateAnswerPayload
from trid3nt_harness.inputs.gate import confirm, pending
from trid3nt_harness.inputs.gate.ask import show_gate
from trid3nt_harness.inputs.gate.errors import GateConfirmationTimeoutError


class _Emitter:
    session_id = "sess-gate"

    def __init__(self) -> None:
        self.sent: list[tuple[str, object]] = []

    async def send_envelope(self, message_type: str, payload: object) -> None:
        self.sent.append((message_type, payload))


async def _answer(emitter: _Emitter, answer: str) -> None:
    for _ in range(400):
        if emitter.sent and emitter.sent[0][1].gate_id in pending._PENDING_CONFIRMATIONS:
            break
        await asyncio.sleep(0.005)
    gate_id = emitter.sent[0][1].gate_id
    pending._PENDING_CONFIRMATIONS[gate_id][1].set_result(GateAnswerPayload(gate_id=gate_id, answer=answer))


@pytest.fixture
def emitter(monkeypatch):
    fake = _Emitter()
    monkeypatch.setattr(pe, "current_emitter", lambda: fake)
    monkeypatch.setattr(confirm, "GATE_WAIT_CAP_S", 5)
    monkeypatch.setattr(review, "_HOST", {"show": show_gate})
    return fake


@pytest.mark.asyncio
async def test_the_request_carries_the_question_options_and_warnings_and_the_answer_comes_back(emitter):
    answering = asyncio.create_task(_answer(emitter, "2. geoclaw"))
    token = review.bind_warnings()
    try:
        review.warn("a datum moved", hint="state another")
        answer = await review.gate("Choose a model template.", ["1. telemac2d", "2. geoclaw"])
    finally:
        review.unbind_warnings(token)
    await answering
    assert answer == "2. geoclaw"
    (kind, request), = emitter.sent
    assert kind == "gate-request"
    assert request.question == "Choose a model template." and request.options == ["1. telemac2d", "2. geoclaw"]
    assert [(w.text, w.hint) for w in request.warnings] == [("a datum moved", "state another")]
    assert not pending._PENDING_CONFIRMATIONS


@pytest.mark.asyncio
async def test_an_answer_that_is_not_an_option_refuses(emitter):
    answering = asyncio.create_task(_answer(emitter, "3. nothing"))
    with pytest.raises(DeclarationError) as refused:
        await review.gate("Which?", ["1. a", "2. b"])
    await answering
    assert refused.value.error_code == "GATE_ANSWER_UNKNOWN"


@pytest.mark.asyncio
async def test_an_unanswered_gate_expires_typed_and_leaves_nothing_parked(emitter, monkeypatch):
    monkeypatch.setattr(confirm, "GATE_WAIT_CAP_S", 0.1)
    with pytest.raises(GateConfirmationTimeoutError) as expired:
        await review.gate("Run it?")
    assert expired.value.error_code == "CONFIRMATION_TIMEOUT"
    assert not pending._PENDING_CONFIRMATIONS


@pytest.mark.asyncio
async def test_with_no_session_the_gate_refuses_no_session(monkeypatch):
    monkeypatch.setattr(pe, "current_emitter", lambda: None)
    monkeypatch.setattr(review, "_HOST", {"show": show_gate})
    with pytest.raises(DeclarationError) as refused:
        await review.gate("Which?", ["1. a", "2. b"])
    assert refused.value.error_code == "NO_SESSION"
    assert "AUTO" in refused.value.hint
