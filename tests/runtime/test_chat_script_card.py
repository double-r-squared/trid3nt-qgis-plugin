"""The run gate of a sheet: asked once, over the filled sheet; a managed case script asks it at the script instead."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from trid3nt.errors import DeclarationError
from trid3nt.inputs import review as gate
from trid3nt.runtime import script
from trid3nt.runtime.review import _review


def _sheet():
    return SimpleNamespace(filled={"A": 1}, required=lambda: ())


async def _fill(values, edits):
    assert edits == {}
    return _sheet()


def test_the_sheet_is_held_on_one_run_gate_that_lists_what_runs(monkeypatch):
    seen = []

    async def show(question, options, warnings):
        seen.append((question, options))
        return "yes"

    monkeypatch.setattr(gate, "_HOST", {"show": show})
    sheet = asyncio.run(_review(_fill, {"spill_duration_s": 300}, workflow="telemac_dye_release", title="Review it"))
    assert sheet.filled == {"A": 1}
    question, options = seen[0]
    assert options == ("yes", "no") and question.startswith("Run telemac_dye_release?")
    assert "spill_duration_s = 300" in question and "Review it" in question


def test_a_no_ends_the_run_with_the_decline_code(monkeypatch):
    async def show(question, options, warnings):
        return "no"

    monkeypatch.setattr(gate, "_HOST", {"show": show})
    with pytest.raises(DeclarationError) as refused:
        asyncio.run(_review(_fill, {}, workflow="w", title=""))
    assert refused.value.error_code == "USER_INPUT_CANCELLED"


def test_a_managed_case_script_asks_nothing_here(monkeypatch):
    async def show(question, options, warnings):
        raise AssertionError("asked")

    monkeypatch.setattr(gate, "_HOST", {"show": show})
    monkeypatch.setattr(script, "_HOST", lambda: lambda *args: {})
    with script.capture({}) as captured:
        captured.managed = True
        asyncio.run(_review(_fill, {}, workflow="w", title=""))
