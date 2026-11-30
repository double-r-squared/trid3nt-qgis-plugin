"""A turn's closing reply joins the live model history from the persistence write, so the next
turn's contents hold user, model, user in order, and a case switch keeps it out of the new case."""

import pytest

from trid3nt.store.cases import make_file_persistence
from trid3nt_contracts.case import CaseCommandEnvelopePayload
from trid3nt_contracts.common import new_ulid
from trid3nt_harness.model.adapters.adapter import TextDeltaEvent
from trid3nt_harness.model.adapters.model_selection import ModelSettings
from trid3nt_server import server
from trid3nt_server.server.turn import stream as stream_mod


class _Socket:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)


async def _turn(ws, state, text):
    await server._prepare_user_turn(ws, state, text)
    await server._dispatch_model_turn_and_persist(ws, state, ModelSettings(model="x"), text, "off")


def _shape(contents):
    return [(m.role, m.parts[0].text) for m in contents]


@pytest.fixture
def session(tmp_path, monkeypatch):
    server.set_persistence(make_file_persistence(base_dir=tmp_path))
    seen = []

    async def scripted(*args, **kwargs):
        seen.append(_shape(args[0] if args else kwargs["contents"]))
        yield TextDeltaEvent(delta="REPLY-%d" % len(seen))

    monkeypatch.setattr(stream_mod, "stream_events_with_contents", scripted)
    yield _Socket(), server.SessionState(session_id=new_ulid()), seen
    server.set_persistence(None)


@pytest.mark.asyncio
async def test_second_turn_holds_user_model_user(session):
    ws, state, seen = session
    await server._handle_case_command(ws, state, CaseCommandEnvelopePayload(command="create", args={"title": "A"}))
    await _turn(ws, state, "hello")
    await _turn(ws, state, "again")
    assert seen[1] == [("user", "hello"), ("model", "REPLY-1"), ("user", "again")]


@pytest.mark.asyncio
async def test_case_switch_keeps_reply_out_of_new_case(session):
    ws, state, seen = session
    await server._handle_case_command(ws, state, CaseCommandEnvelopePayload(command="create", args={"title": "A"}))
    await _turn(ws, state, "hello")
    await server._handle_case_command(ws, state, CaseCommandEnvelopePayload(command="create", args={"title": "B"}))
    await _turn(ws, state, "again")
    assert seen[1] == [("user", "again")]
