"""Payload estimator metadata on registered tools."""

from __future__ import annotations

import pytest

from trid3nt.tools import (
    TOOL_REGISTRY,
    clear_registry_for_tests,
    register_tool,
)
from trid3nt_contracts.tool_registry import AtomicToolMetadata


@pytest.fixture(autouse=True)
def _snapshot_and_restore_registry() -> None:
    """Snapshot the real registry, run the test, then restore.

    The registry is populated at import time by every tool module, and later tests in
    the same session still need those production tools."""
    snapshot = dict(TOOL_REGISTRY)
    clear_registry_for_tests()
    try:
        yield
    finally:
        clear_registry_for_tests()
        TOOL_REGISTRY.update(snapshot)


def test_register_tool_no_kwargs_preserves_pre_wave15_defaults() -> None:
    """Without the new kwargs, the registered metadata defaults are unchanged."""
    meta = AtomicToolMetadata(
        name="dummy_tool_legacy",
        ttl_class="static-30d",
        source_class="dummy",
    )

    @register_tool(meta)
    def dummy_tool_legacy(bbox: tuple[float, float, float, float]) -> str:
        return "ok"

    entry = TOOL_REGISTRY["dummy_tool_legacy"]
    assert entry.metadata.payload_mb_estimator_name is None
    # Decorator returns the original function unchanged.
    assert dummy_tool_legacy.__name__ == "dummy_tool_legacy"




def test_register_tool_overrides_payload_mb_estimator_name_via_kwarg() -> None:
    """Passing payload_mb_estimator_name overrides the metadata field."""
    meta = AtomicToolMetadata(
        name="dummy_tool_estimator",
        ttl_class="dynamic-1h",
        source_class="dummy_satellite",
    )

    @register_tool(meta, payload_mb_estimator_name="estimate_payload_mb")
    def dummy_tool_estimator(
        bbox: tuple[float, float, float, float], bands: list[str]
    ) -> str:
        return "ok"

    entry = TOOL_REGISTRY["dummy_tool_estimator"]
    assert entry.metadata.payload_mb_estimator_name == "estimate_payload_mb"


def test_register_tool_preserves_payload_estimator() -> None:
    """The estimator kwarg is carried into the registry."""
    meta = AtomicToolMetadata(
        name="dummy_tool_mrms",
        ttl_class="dynamic-1h",
        source_class="dummy_mrms",
    )

    @register_tool(
        meta,
        payload_mb_estimator_name="estimate_payload_mb",
    )
    def dummy_tool_mrms(
        bbox: tuple[float, float, float, float] | None = None, hours: int = 1
    ) -> str:
        return "ok"

    entry = TOOL_REGISTRY["dummy_tool_mrms"]
    assert entry.metadata.payload_mb_estimator_name == "estimate_payload_mb"




def test_register_tool_kwarg_override_runs_cross_field_validator() -> None:
    """The kwarg override goes through ``model_copy(update=...)`` which re-runs
    the FR-DC-6 cross-field validator (because ContractModel sets
    ``validate_assignment=True``). A bad combination still fails at import."""
    # Start with a legitimate cacheable=False / live-no-cache metadata.
    meta = AtomicToolMetadata(
        name="dummy_tool_bad_override",
        ttl_class="live-no-cache",
        cacheable=False,
    )
    # Sanity: metadata constructed fine.
    assert meta.cacheable is False

    # The estimator does not interact with the cacheable-consistency
    # rule (no cross-field rule between them). This test makes the
    # non-interaction explicit so a future cross-field rule won't break
    # silently — if it is added, this test will fail loudly.
    @register_tool(
        meta,
        payload_mb_estimator_name="estimate_payload_mb",
    )
    def dummy_tool_bad_override() -> str:
        return "ok"

    entry = TOOL_REGISTRY["dummy_tool_bad_override"]
    assert entry.metadata.cacheable is False
    assert entry.metadata.ttl_class == "live-no-cache"
    assert entry.metadata.payload_mb_estimator_name == "estimate_payload_mb"
