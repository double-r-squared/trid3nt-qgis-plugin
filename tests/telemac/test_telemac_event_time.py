"""``event_time``: the moment a scenario is read at, seated once on the runtime.

Offline coverage that the lever reaches every template that takes it and that a
malformed moment is refused by the LEVER - typed, before any template sees the
value - rather than falling back to the latest cycle a source happens to hold.
"""
from __future__ import annotations

import inspect

import pytest

from trid3nt_harness.model.adapters.adapter import _tool_schema

from trid3nt.templates.telemac.do_sag import do_sag as do_sag_mod
from trid3nt.templates.telemac.dye_release import dye_release as dye_mod
from seated import value_inputs


@pytest.mark.parametrize("mod, fn_name", [
    (do_sag_mod, "telemac_do_sag"), (dye_mod, "telemac_dye_release")])
def test_template_surfaces_event_time_knob(mod, fn_name):
    fn = getattr(mod, fn_name)
    assert "event_time" in inspect.signature(fn).parameters
    # The row is the RUNTIME's, seated onto the workflow rather than restated in
    # the template's own class body.
    rows = {p.name: p for p in value_inputs(fn.workflow)}
    assert "event_time" in rows
    # Both read a record at a window, so the moment is on the wire's required list.
    assert rows["event_time"].required is True
    assert "event_time" in _tool_schema(fn)["required"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mod, fn_name", [
    (do_sag_mod, "telemac_do_sag"), (dye_mod, "telemac_dye_release")])
async def test_malformed_event_time_refuses_it_never_falls_back_to_latest(
        mod, fn_name):
    """A garbage event_time must not silently read the latest cycle instead."""
    fn = getattr(mod, fn_name)
    out = await fn(event_time="not-a-date")
    assert isinstance(out, dict) and out["status"] == "error"
    assert out["error_code"] == "EVENT_TIME_INVALID"
    assert "event_time" in out["error_message"]


def test_event_time_is_required_exactly_where_a_record_is_read():
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    for name, entry in TEMPLATE_ENTRIES.items():
        workflow = getattr(entry.fn, "workflow", None)
        if workflow is None or not workflow.moment:
            continue
        reads = any(row.data_class and getattr(row.slot, "record", False)
                    for row in workflow.inputs)
        assert ("event_time" in _tool_schema(entry.fn).get("required", [])) is reads, name


def test_a_template_reading_no_record_keeps_event_time_stated_only():
    from trid3nt.entries import CATALOGS
    TEMPLATE_ENTRIES = CATALOGS["template"]

    assert not TEMPLATE_ENTRIES["artemis_harbor_agitation"].fn.workflow.input("event_time").required
