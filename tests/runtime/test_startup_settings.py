"""The values the daemon reads once at start are settings: the user's file over the default, never the environment."""

from __future__ import annotations

import pytest

from trid3nt.runtime.module import SlotRefused
from trid3nt.settings import resolve, startup, state_session_run

_STARTUP = ("AGENT_HOST", "AGENT_PORT", "AGENT_LOG_FILE", "DOCKER_HOST", "HEADLESS_QGIS",
            "MODEL_PROVIDER", "MODEL_BASE_URL", "MODEL")


def test_each_startup_value_holds_the_default_the_start_script_gave_it(user_settings):
    user_settings(MODEL_PROVIDER=None)
    assert [startup(name) for name in _STARTUP] == ["0.0.0.0", 8765, "", "", True, "openai", "", ""]
    assert resolve("VERBOSE") == (1, "default")


@pytest.mark.parametrize("name, env", [
    ("AGENT_HOST", "TRID3NT_AGENT_HOST"), ("DOCKER_HOST", "DOCKER_HOST"), ("MODEL_PROVIDER", "MODEL_PROVIDER"),
    ("MODEL_BASE_URL", "TRID3NT_OPENAI_BASE_URL"), ("MODEL", "TRID3NT_OPENAI_MODEL")])
def test_the_users_file_beats_the_default_and_the_environment_states_nothing(monkeypatch, user_settings, name, env):
    user_settings(**{name: "from-the-file"})
    monkeypatch.setenv(env, "from-the-environment")
    assert startup(name) == "from-the-file"
    user_settings(MODEL_PROVIDER=None)
    assert startup(name) == dict(zip(_STARTUP, ["0.0.0.0", 8765, "", "", True, "openai", "", ""]))[name]


@pytest.mark.parametrize("name", _STARTUP)
def test_a_run_never_states_a_startup_value(name):
    with pytest.raises(SlotRefused) as refused:
        state_session_run("s1", name, "x")
    assert "person's own setting" in str(refused.value)


def test_verbose_refuses_a_value_outside_zero_to_two(user_settings):
    from trid3nt.settings import write_user

    for bad in (-1, 3):
        with pytest.raises(SlotRefused):
            write_user("VERBOSE", bad)


def test_the_provider_endpoint_and_model_resolve_from_the_settings(monkeypatch, user_settings):
    from trid3nt_harness.model.adapters.model_selection import model_provider, provider_base_url, provider_model

    user_settings(MODEL_PROVIDER="anthropic", MODEL_BASE_URL="http://localhost:11434/v1", MODEL="qwen3")
    assert (model_provider(), provider_base_url(), provider_model()) == (
        "anthropic", "http://localhost:11434/v1", "qwen3")
    monkeypatch.setenv("TRID3NT_OPENAI_MODEL", "llama3.2:3b")
    assert provider_model() == "qwen3"
