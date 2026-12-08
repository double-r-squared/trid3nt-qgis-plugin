"""The solver confirm gate on the DISPATCH path, not the inner composer.

The gate builds its card from the pure extraction and emits it as a
``tool-payload-warning``; approve injects ``confirmed=True`` while cancel and
timeout fail closed with a typed error and NO dispatch;
extraction failure falls through to the param error."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _cap_gate_waits(monkeypatch):
    """Cap every user-decision gate wait so a headless run never hangs.

    Production leaves ``GATE_WAIT_CAP_S`` unset; the dedicated timeout test
    tightens the cap so it reaches the honest fail-closed path fast."""
    monkeypatch.setattr("trid3nt_harness.inputs.gate.confirm.GATE_WAIT_CAP_S", 5)


def test_session_operations_are_catalog_entries() -> None:
    from trid3nt.entries import CATALOGS
    from trid3nt_harness.tools.search.tool_retrieval import CORE_FLOOR

    assert {"native:slope", "native:clip", "native:buffer"} == set(CATALOGS["qgis"])
    assert CORE_FLOOR.isdisjoint(CATALOGS["qgis"])


def test_gate_memory_key_bboxless_tool_uses_full_args() -> None:
    """A gated tool with no bbox arg (e.g. the point-driven groundwater plume)
    keys on the full normalized args dict, so ANY arg change gates fresh."""
    from trid3nt_server import server

    k1 = server._gate_memory_key(
        "modflow_contaminant_plume", {"contaminant": "TCE", "release_rate_kg_s": 3.0}
    )
    k2 = server._gate_memory_key(
        "modflow_contaminant_plume", {"contaminant": "TCE", "release_rate_kg_s": 3.1}
    )
    assert k1 != k2
