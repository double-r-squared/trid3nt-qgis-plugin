"""A reviewed study's run gate crosses a JSON transport to the host that holds the person."""

import json
from types import SimpleNamespace

import pytest

from trid3nt.errors import DeclarationError
from trid3nt.inputs import review
from trid3nt.workspace.run_messages import RunEvent
from trid3nt.workspace.script_run import ReviewRequest, ReviewResponse, study_run_gate


def test_review_request_and_reply_are_structured_transport_values():
    request = ReviewRequest(id="g", question="Run the study?", options=["yes", "no"],
                            warnings=[{"text": "about 80 MB", "hint": None}])
    restored = ReviewRequest.model_validate(json.loads(request.model_dump_json()))
    assert restored == request
    reply = ReviewResponse(id=restored.id, answer="yes")
    assert ReviewResponse.model_validate(json.loads(reply.model_dump_json())) == reply
    assert ReviewResponse(id="g").answer is None


@pytest.mark.asyncio
async def test_parent_answers_the_study_gate_through_the_host(monkeypatch):
    from trid3nt.workspace.runner import _messages
    from trid3nt_server.server.dispatch.script_child import _Relay

    request = ReviewRequest(id="g", question="Run the study?\n- method = pestpp-ies", options=["yes", "no"],
                            warnings=[{"text": "about 80 MB", "hint": "a smaller window"}])
    messages = iter([RunEvent.event("review", request.model_dump(mode="json")).model_dump(),
                     RunEvent.event("complete", None, {"ok": True}).model_dump()])
    sent = []

    def recv():
        value = next(messages, None)
        if value is None:
            raise EOFError
        return value

    async def show(question, options, warnings):
        assert question == request.question and options == ("yes", "no")
        assert [(c.text, c.hint) for c in warnings] == [("about 80 MB", "a smaller window")]
        return "yes"

    async def wait():
        return 0

    monkeypatch.setattr(review, "_HOST", {"show": show})
    result = await _messages(SimpleNamespace(recv=recv, send=sent.append), SimpleNamespace(wait=wait),
                             _Relay(None), {"case": "reviewed"})
    assert result == ("complete", None, {"ok": True})
    assert sent[0] == {"case": "reviewed"}
    assert ReviewResponse.model_validate(sent[1]) == ReviewResponse(id="g", answer="yes")


@pytest.mark.asyncio
async def test_a_study_without_a_child_asks_the_run_gate_here(monkeypatch):
    async def show(question, options, warnings):
        return "no"

    monkeypatch.setattr(review, "_HOST", {"show": show})
    with pytest.raises(DeclarationError) as refused:
        await study_run_gate("Run the study?", details=["method = pestpp-ies"])
    assert refused.value.error_code == "USER_INPUT_CANCELLED"
