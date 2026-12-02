"""The template catalog and tool-call adapter have distinct readers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest

from trid3nt import tools as agent_tools
from trid3nt.entries import CATALOGS
from trid3nt_harness.model.adapters.adapter import (
    FunctionCallEvent,
    TextDeltaEvent,
    build_tool_declarations,
    stream_events,
    system_prompt,
)


#: The engine template these three tests route through - a registered template
#: whose docstring is the model's only routing signal for its question class.
_TEMPLATE = "telemac_dye_release"




def test_engine_template_in_registry():
    """The template must be registered and every dissolved DOOR name gone."""
    import trid3nt.tools  # noqa: F401 -- template registration side-effect

    assert _TEMPLATE in CATALOGS["template"]
    for door in ("run_sfincs", "run_model_flood_scenario", "run_telemac"):
        assert door not in agent_tools.TOOL_REGISTRY, (
            f"{door} was dissolved; the template stands alone"
        )




def test_build_tool_declarations_excludes_the_template():
    """A template entry cannot enter the tool schema."""
    import trid3nt.tools  # noqa: F401 -- template registration side-effect

    decls = build_tool_declarations(agent_tools.TOOL_REGISTRY)
    names = [d.name for d in decls]
    assert _TEMPLATE not in names




@pytest.mark.asyncio
async def test_stream_events_yields_function_call_event(fake_llm):
    """stream_events demultiplexes a function_call turn into a FunctionCallEvent."""

    # Script one fake turn that emits a single function call; the scripted
    # provider surfaces it as a FunctionCallEvent (client arg is ignored).
    fake_llm.script([
        fake_llm.call(
            _TEMPLATE,
            {"location": "Fort Myers, FL", "substance": "dye"},
            call_id="call-abc123",
        ),
    ])

    events: list = []
    async for event in stream_events(
        None,
        "gemini-2.5-pro",
        "Track a dye release down the river at Fort Myers, FL",
        tool_declarations=[],  # declarations already built; skip here
        system_prompt=system_prompt(),
    ):
        events.append(event)

    assert len(events) == 1
    evt = events[0]
    assert isinstance(evt, FunctionCallEvent), (
        f"Expected FunctionCallEvent, got {type(evt)}"
    )
    assert evt.name == _TEMPLATE
    assert evt.args.get("location") == "Fort Myers, FL"
    assert evt.args.get("substance") == "dye"




@pytest.mark.asyncio
async def test_stream_events_yields_text_delta_event(fake_llm):
    """stream_events yields TextDeltaEvent for a normal text response turn."""

    fake_llm.script([fake_llm.text("Hello, I can help with that.")])

    events: list = []
    async for event in stream_events(
        None,
        "gemini-2.5-pro",
        "What is TRID3NT?",
    ):
        events.append(event)

    assert len(events) == 1
    assert isinstance(events[0], TextDeltaEvent)
    assert events[0].delta == "Hello, I can help with that."




def test_template_docstring_covers_user_intent():
    """The docstring must carry the question's own words - it is the routing signal."""
    entry = CATALOGS["template"].get(_TEMPLATE)
    assert entry is not None
    doc = entry.fn.__doc__ or ""
    assert "downstream" in doc, (
        f"{_TEMPLATE} docstring must carry the phrasing a user asks in, or the "
        "model has nothing to match against"
    )
