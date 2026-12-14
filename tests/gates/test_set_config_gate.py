"""``set_config`` goes through the one gate as a yes/no: a range refusal precedes the question, the question names what
changes, only a yes writes, and AUTO never answers it."""

from __future__ import annotations

import json

import pytest

from trid3nt import settings
from trid3nt.errors import DeclarationError
from trid3nt.inputs import review
from trid3nt.render import emission as pe
from trid3nt.runtime.module import SlotRefused
from trid3nt.settings import reader
from trid3nt.tools import TOOL_REGISTRY
from trid3nt.tools.meta.set_config.set_config import SettingDeclinedError, set_config


class _Emitter:
    session_id = "sess-config"


class _Asked(list):
    """The gates the tool showed; ``answers`` are what the person says to them, in order."""

    def __init__(self) -> None:
        super().__init__()
        self.answers: list = []


@pytest.fixture
def asked(monkeypatch):
    monkeypatch.setattr(pe, "current_emitter", lambda: _Emitter())
    monkeypatch.setattr(review, "_HOST", {})
    seen = _Asked()

    async def show(question, options, warnings):
        seen.append((question, options))
        return seen.answers.pop(0)

    review.register_gate(show=show)
    return seen


#: What every test's settings file holds before a test writes it: the suite's provider.
_SUITE = {"MODEL_PROVIDER": "scripted"}


def test_the_tool_is_registered_and_states_its_scopes():
    entry = TOOL_REGISTRY["set_config"]
    assert entry.metadata.ttl_class == "live-no-cache"
    assert "scope" in (entry.fn.__doc__ or "")


@pytest.mark.asyncio
async def test_a_value_outside_the_range_refuses_before_anything_is_asked(asked):
    with pytest.raises(SlotRefused, match="FILL_MAX_DISTANCE"):
        await set_config("FILL_MAX_DISTANCE", 0)
    with pytest.raises(SlotRefused, match="scope"):
        await set_config("FILL_MAX_DISTANCE", 5, scope="forever")
    assert asked == []


@pytest.mark.asyncio
async def test_a_yes_writes_the_user_file_and_the_question_names_what_changes(asked):
    asked.answers.append("yes")
    out = await set_config("fill_max_distance", 200)
    question, options = asked[0]
    assert options == ("yes", "no")
    assert "FILL_MAX_DISTANCE" in question and "200" in question and "user" in question
    assert "100 (default)" in question
    assert out["scope"] == "user" and out["previous"] is None and out["in_force"] == 200
    assert json.loads(reader.user_file().read_text()) == {"MODEL_PROVIDER": "scripted", "FILL_MAX_DISTANCE": 200}


@pytest.mark.asyncio
async def test_a_no_changes_nothing(asked):
    asked.answers.append("no")
    with pytest.raises(SettingDeclinedError):
        await set_config("FILL_MAX_DISTANCE", 200)
    assert json.loads(reader.user_file().read_text()) == _SUITE


@pytest.mark.asyncio
async def test_auto_does_not_answer_a_settings_change(asked, user_settings):
    user_settings(AUTO=True)
    asked.answers.append("no")
    with pytest.raises(SettingDeclinedError):
        await set_config("FILL_MAX_DISTANCE", 200)
    assert len(asked) == 1
    assert json.loads(reader.user_file().read_text()) == {"MODEL_PROVIDER": "scripted", "AUTO": True}


@pytest.mark.asyncio
async def test_run_scope_binds_the_sessions_next_run_and_a_reset_unbinds_it(asked):
    asked.answers.extend(["yes", "yes"])
    await set_config("FILL_MAX_DISTANCE", 30, scope="run")
    assert settings.session_run("sess-config") == {"FILL_MAX_DISTANCE": 30}
    assert settings.resolve("FILL_MAX_DISTANCE") == (30, "run")
    assert json.loads(reader.user_file().read_text()) == _SUITE
    await set_config("FILL_MAX_DISTANCE", reset=True, scope="run")
    assert settings.session_run("sess-config") == {}
    settings.clear_session_run()


@pytest.mark.asyncio
async def test_with_no_host_the_call_refuses_with_a_hint_rather_than_writes(monkeypatch):
    monkeypatch.setattr(review, "_HOST", {})
    with pytest.raises(DeclarationError) as refused:
        await set_config("FILL_MAX_DISTANCE", 200)
    assert refused.value.error_code == "GATE_ANSWER_REQUIRED"
    assert json.loads(reader.user_file().read_text()) == _SUITE
