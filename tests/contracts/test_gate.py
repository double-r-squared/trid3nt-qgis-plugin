"""The gate wire pair: a request carries a question, unique options and its warnings; an answer carries the gate id and one string."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from trid3nt_contracts import new_ulid
from trid3nt_contracts.gate import GateAnswerPayload, GateRequestPayload, GateWarning
from trid3nt_contracts.ws import AGENT_TO_CLIENT_PAYLOADS, CLIENT_TO_AGENT_PAYLOADS


def test_the_pair_rides_the_wire_tables() -> None:
    assert AGENT_TO_CLIENT_PAYLOADS["gate-request"] is GateRequestPayload
    assert CLIENT_TO_AGENT_PAYLOADS["gate-answer"] is GateAnswerPayload


def test_a_request_carries_its_question_options_and_warnings() -> None:
    request = GateRequestPayload(
        gate_id=new_ulid(), question="Run it?", options=["yes", "no"],
        warnings=[GateWarning(text="about 80 MB to fetch", hint="a smaller bbox fetches less")])
    assert request.options == ["yes", "no"] and request.warnings[0].hint
    assert request.model_dump()["envelope_type"] == "gate-request"


def test_a_request_needs_an_option_and_refuses_a_duplicate() -> None:
    with pytest.raises(ValidationError):
        GateRequestPayload(gate_id=new_ulid(), question="Run it?", options=[])
    with pytest.raises(ValidationError):
        GateRequestPayload(gate_id=new_ulid(), question="Run it?", options=["yes", "yes"])


def test_an_answer_is_a_gate_id_and_one_string() -> None:
    gate_id = new_ulid()
    answer = GateAnswerPayload(gate_id=gate_id, answer="2. telemac2d")
    assert answer.gate_id == gate_id and answer.answer == "2. telemac2d"
    with pytest.raises(ValidationError):
        GateAnswerPayload(gate_id=gate_id, answer="")
    with pytest.raises(ValidationError):
        GateAnswerPayload(gate_id="not-a-ulid", answer="yes")
