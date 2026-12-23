"""Pin the template catalog and the discoverability of each declaration."""

from __future__ import annotations

import pytest

import trid3nt_server.main as _main
from trid3nt.assist.search import search
from trid3nt.assist import retrieval

#: The engine templates the tree registers. Pinned as a SET, not derived: a
#: template that stops registering is a capability that silently left, and the
#: retrieval matrix below is only a guarantee if the roster it walks is fixed.
EXPECTED_TEMPLATES = {
    "assimilate",
    "optimize",
    "tradeoff",
    "telemac_dye_release",
    "telemac_oil_spill",
    "telemac_bed_scour",
    "telemac_sediment_plume",
    "telemac_channel_dredging",
    "telemac_do_sag",
    "telemac_water_temperature",
    "telemac_micropollutant_release",
    "telemac_eutrophication",
    "telemac_ice_cover",
    "telemac_rain_on_grid",
    "telemac_rain_on_soil",
    "telemac3d_stratified_flow",
    "artemis_harbor_agitation",
    "tomawac_nearshore_waves",
    "tomawac_wave_driven_currents",
    "modflow_water_table",
    "modflow_plume",
    "modflow_pumping_drawdown",
    "modflow_streamflow_depletion",
    "geoclaw_tsunami_inundation",
    "geoclaw_storm_surge",
    "openquake_scenario_shaking",
    "openquake_hazard_map",
    "swmm",
    "swmm_design_storm_flooding",
    "mascaret",
    "mascaret_flood_wave",
    "calibrate",
    "telemac2d",
    "telemac3d",
    "artemis",
    "tomawac",
    "mf6_gwf",
    "geoclaw",
    "pestpp",
    "epanet",
    "openquake",
}

# The 10 deleted engine-door concierge tools.
DELETED_DOORS = {
    "run_sfincs",
    "run_swmm",
    "run_modflow",
    "run_telemac",
    "run_swan",
    "run_elmfire",
    "run_geoclaw",
    "run_landlab",
    "run_openquake",
    "run_pelicun",
}


def _full_registry():
    _main._import_tools_registry()
    from trid3nt.tools import TOOL_REGISTRY

    return TOOL_REGISTRY


def test_no_engine_door_survives():
    """No tool carries tier=door, and none of the 10 door names is registered."""
    reg = _full_registry()
    doors = [n for n, e in reg.items() if getattr(e.metadata, "tier", "general") == "door"]
    assert doors == [], f"engine doors must be dissolved; still registered: {doors}"
    still = DELETED_DOORS & set(reg)
    assert still == set(), f"deleted door names must be gone (no alias): {sorted(still)}"


def test_all_templates_registered_in_the_catalog():
    from trid3nt.entries import CATALOGS

    reg = CATALOGS["template"]
    meshes = {"channel", "coast", "nested_coast", "nested_domain", "triangles"}
    assert set(reg) == EXPECTED_TEMPLATES | meshes
    assert EXPECTED_TEMPLATES.isdisjoint(_full_registry())
    for name in EXPECTED_TEMPLATES:
        entry = reg[name]
        assert callable(entry.fn), f"{name} is not callable"
        assert getattr(entry.metadata, "engine", None), f"{name} missing engine tag"


@pytest.fixture
def warm_index(monkeypatch):
    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    yield


def _template_corpus() -> dict[str, list[str]]:
    """Each template's and declared entry's co-located queries."""
    from trid3nt.templates import queries

    return queries()


@pytest.mark.asyncio
async def test_every_template_surfaces_in_top8(warm_index):
    """Each template surfaces in its declared template search scope."""
    corpus = _template_corpus()
    misses: dict[str, list[str]] = {}
    for tmpl in sorted(EXPECTED_TEMPLATES):
        queries = corpus.get(tmpl, [])
        assert queries, f"{tmpl} has NO corpus queries (retrieval-corpus-first rule)"
        surfaced = False
        for query in queries:
            result = search("templates", query, limit=8)
            if tmpl in {row["name"] for row in result}:
                surfaced = True
                break
        if not surfaced:
            misses[tmpl] = queries
    assert not misses, (
        "these templates surface in NO top-8 for any corpus query "
        f"(discovery is broken -- doors cannot die): {sorted(misses)}"
    )
