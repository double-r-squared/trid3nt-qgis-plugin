"""A live workflow captures its reviewed script before it starts solving."""

import pytest

from trid3nt.runtime.fill import Fill
from trid3nt.runtime.workflow import Deck, RunResult, Workflow


@pytest.mark.asyncio
async def test_lifecycle_surfaces_the_script_refusal_without_solving(monkeypatch):
    from trid3nt.runtime import script
    from trid3nt.errors import DeclarationError

    events = []
    flow = object.__new__(Workflow)
    state = Fill(flow)
    reviewed = Deck(state, run_id="RUN")

    async def prepared(state):
        events.append("prepare")
        return reviewed

    async def solved(deck):
        assert deck is reviewed
        events.append("solve")
        return RunResult("value")

    monkeypatch.setattr(flow, "prepared", prepared)
    monkeypatch.setattr(flow, "_solved", solved)

    def collect(capture, deck):
        assert deck is reviewed
        assert capture.wire == {"spill_duration_s": 300}
        events.append("script")
        return {"code": "GATE_INPUT_REQUIRED"}

    monkeypatch.setattr(script, "_HOST", lambda: collect)
    with script.capture({"spill_duration_s": 300}) as record:
        with pytest.raises(DeclarationError) as refused:
            await flow._launched(state)
        assert refused.value.error_code == "GATE_INPUT_REQUIRED"
        assert record.receipt == {"code": "GATE_INPUT_REQUIRED"}
    assert events == ["prepare", "script"]
