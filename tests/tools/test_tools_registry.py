"""Unit tests for the atomic-tool registry.

``@register_tool`` populates ``TOOL_REGISTRY`` and returns the function
unchanged; a duplicate name raises ``ToolRegistrationError``;
``get_registered_tools`` returns a sorted snapshot; the eager imports populate
the registry at package import; a non-``AtomicToolMetadata`` argument is refused."""

from __future__ import annotations

import pytest
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt import tools as agent_tools
from trid3nt.entries import CATALOGS
from trid3nt.tools import (
    RegisteredTool,
    ToolRegistrationError,
    get_registered_tools,
    register_tool,
)


def test_register_tool_decorator_populates_registry(empty_registry):
    """Decorating a function registers it and returns the original fn."""

    md = AtomicToolMetadata(
        name="fetch_demo",
        ttl_class="static-30d",
        source_class="demo",
        cacheable=True,
    )

    @register_tool(md)
    def fetch_demo(x: int) -> int:
        return x * 2

    assert "fetch_demo" in empty_registry
    entry = empty_registry["fetch_demo"]
    assert isinstance(entry, RegisteredTool)
    assert entry.metadata is md
    assert entry.fn is fetch_demo
    # Returned fn is callable directly (decorator does not wrap).
    assert fetch_demo(21) == 42
    assert entry.module == fetch_demo.__module__


def test_register_tool_duplicate_name_fails_fast(empty_registry):
    """A second registration under the same name raises at import time."""
    md = AtomicToolMetadata(
        name="dupe",
        ttl_class="dynamic-1h",
        source_class="dupe",
        cacheable=True,
    )

    @register_tool(md)
    def first() -> None:
        return None

    md2 = AtomicToolMetadata(
        name="dupe",
        ttl_class="dynamic-1h",
        source_class="dupe",
        cacheable=True,
    )
    with pytest.raises(ToolRegistrationError) as exc:

        @register_tool(md2)
        def second() -> None:  # pragma: no cover — must not register
            return None

    assert "dupe" in str(exc.value)
    assert "FR-CE-8" in str(exc.value)


def test_register_tool_rejects_non_metadata_argument():
    """Passing a dict / string / random object raises TypeError."""
    with pytest.raises(TypeError, match="AtomicToolMetadata"):
        register_tool({"name": "bad"})  # type: ignore[arg-type]


def test_get_registered_tools_returns_sorted_snapshot(empty_registry):
    """Snapshot is sorted by name for deterministic startup logs / diffs."""

    @register_tool(
        AtomicToolMetadata(
            name="b_tool", ttl_class="static-30d", source_class="b", cacheable=True
        )
    )
    def b_tool() -> None:
        return None

    @register_tool(
        AtomicToolMetadata(
            name="a_tool", ttl_class="static-30d", source_class="a", cacheable=True
        )
    )
    def a_tool() -> None:
        return None

    snapshot = get_registered_tools()
    assert [t.metadata.name for t in snapshot] == ["a_tool", "b_tool"]


def test_eager_import_registers_meta_tools():
    """Importing ``trid3nt.tools`` populates the registry on its own.

    A module-level ``@register_tool`` fires at package import with no fixture, and
    the dead ``mongo_query`` stub must NOT be there."""
    # No fixture: we deliberately use the live registry populated by import.
    assert "run_pyqgis" not in agent_tools.TOOL_REGISTRY
    assert "run_pyqgis" not in CATALOGS["qgis"]
    assert "mongo_query" not in agent_tools.TOOL_REGISTRY

    ce = CATALOGS["qgis"]["native:slope"]
    assert ce.metadata.ttl_class == "live-no-cache"
    assert ce.metadata.cacheable is False


def test_misconfigured_metadata_fails_at_construction():
    """``cacheable=True`` with ``ttl_class='live-no-cache'`` is refused.

    The cross-field validator runs at pydantic construction, so the call dies before
    the decorator factory sees it."""
    with pytest.raises(Exception):
        AtomicToolMetadata(
            name="bad",
            ttl_class="live-no-cache",
            source_class="bad",
            cacheable=True,
        )


def test_global_query_scope_audit():
    """The live registry carries exactly the intended global-capable set.

    A tool is global-capable when its natural use is a no-bbox query with a bounded
    payload; everything else is bbox-required, a wrong ``True`` being a huge download."""
    from trid3nt.entries import CATALOGS

    from trid3nt.sources._router.registration import get_spec

    registry = CATALOGS["source"]

    # Tools that legitimately run global/CONUS-wide with no bbox.
    expected_global_capable = {
        "noaa.nws.alerts.active_nationwide",       # /alerts/active CONUS sweep (this job)
        "copernicus.reanalysis_era5_single_levels",        # ERA5 is a global reanalysis grid
        "noaa.mrms.qpe",               # CONUS radar QPE mosaic
        "nifc.wfigs.interagency_perimeters_current",   # active national fire perimeters
        "usace.nid",             # NID CONUS sweep (ArcGIS query)
        "usace.nld.leveed_areas",
        "usace.nld.system_routes",
        "usace.nld.embankments",
        "usgs.comcat.earthquakes",       # FDSN is global; "recent major quakes worldwide" is bounded (limit=20000, <=366d window)
        "usgs.hans.volcano_alerts",    # HANS alert list is ~70 volcanoes, tiny/bounded
        "chc.chirps",   # quasi-global 0.05deg rainfall grid (~14MB), bounded like ERA5
        "gem.global_active_faults",          # GEM Global Active Faults is one bounded worldwide GeoJSON, bbox-filtered to AOI; no-bbox returns the global fault set (task #199)
        "noaa.ncei.storm_events",        # national NCEI severe-weather DB; bbox/state-less = legit CONUS-year sweep
        "noaa.ncei.tsunamis",         # NCEI global historical tsunami DB is a bounded event list
    }

    # The set of tools actually flagged True must match exactly — this both
    # confirms every intended flip landed and guards against an accidental
    # future flip of a bbox-required tool.
    actual_global_capable = {
        name
        for name, entry in registry.items()
        if get_spec(name) is not None and get_spec(name).supports_global_query
    }
    assert actual_global_capable == expected_global_capable, (
        "supports_global_query=True set drifted from the audited set; "
        f"unexpected={actual_global_capable - expected_global_capable}, "
        f"missing={expected_global_capable - actual_global_capable}"
    )

    # Explicitly assert the headline flip.
    assert get_spec("noaa.nws.alerts.active_nationwide").supports_global_query is True

    # Representative bbox-required tools must remain False (a global query on
    # any of these would be an absurd / unbounded download).
    for bbox_required in (
        "usgs.three_dep.one_3_arcsec",
        "openstreetmap.buildings",
        "nasa.firms.active_fire",   # FIRMS AREA endpoint rejects a global bbox
        "meta.hrsl_general",
        "usfws.nwi.wetlands",
    ):
        assert bbox_required in registry, f"{bbox_required} not registered"
        assert (
            get_spec(bbox_required).supports_global_query is False
        ), f"{bbox_required} must require a bbox (supports_global_query=False)"
