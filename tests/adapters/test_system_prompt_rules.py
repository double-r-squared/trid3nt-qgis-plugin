"""The openai path closes its system prompt with the same two rules the start script used to add in part."""

from __future__ import annotations

from trid3nt_harness.model.adapters.openai_adapter import contents_to_openai_messages

_RULES = (
    "Never end a reply with an offer, suggestion, or recommendation for a next step "
    "(no 'Would you like...', no 'I can also...'). State what was done or found, then stop. "
    "The user decides what happens next. Fetch and composer tools publish their own layers. "
    "If a fetch returns no data, say so and stop.\n"
    "Fetch and composer tools publish their own layers - only call publish_layer when you have a handle "
    "returned by a previous tool result, passed verbatim. If a fetch returns no data, say so and stop.")


def test_the_prompt_ends_with_the_rules_whatever_the_environment_says(monkeypatch):
    monkeypatch.delenv("TRID3NT_OPENAI_EXTRA_SYSTEM", raising=False)
    assert contents_to_openai_messages([], system_prompt="ROUTING")[0]["content"] == f"ROUTING\n{_RULES}"
    monkeypatch.setenv("TRID3NT_OPENAI_EXTRA_SYSTEM", "/no_think")
    assert contents_to_openai_messages([], system_prompt="ROUTING")[0]["content"] == f"ROUTING\n/no_think\n{_RULES}"
