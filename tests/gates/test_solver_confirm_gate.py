"""Session operations are catalog entries, not tools."""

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
    from trid3nt_server.server.dispatch.helpers import _default_declarable_registry

    assert {"native:slope", "native:clip", "native:buffer"} <= set(CATALOGS["qgis"])
    assert set(_default_declarable_registry()).isdisjoint(CATALOGS["qgis"])

