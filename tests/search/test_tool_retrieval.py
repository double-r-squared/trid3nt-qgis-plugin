"""Unit tests for ``retrieve_visible_tools``, the built-in surfacing path.

The invariants: ``CORE_FLOOR`` is always a subset, the Case's accrued visible set
is never hidden mid-task, the result is deterministic, k is clamped, and an
error, a cold index or an empty ranking FAILS OPEN to the full registry while an
empty query returns the floor alone. Plus a recall fixture. ASCII only."""

from __future__ import annotations

import pytest

import trid3nt_harness.tools.search.search_tools.search_tools as dd
from trid3nt.tools import TOOL_REGISTRY
from trid3nt_harness.tools.search import tool_retrieval as trmod
from trid3nt_harness.tools.search.tool_retrieval import (
    CORE_FLOOR,
    DEFAULT_K,
    MAX_K,
    retrieve_visible_tools,
)


@pytest.fixture(scope="module")
def warm_index():
    """Warm the discover index with the local hashed backend."""
    from trid3nt.assist import retrieval

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
        dd._get_index()
        yield


def test_core_floor_covers_render_and_analysis_slots():
    assert "generate_chart" in CORE_FLOOR
    assert "run_qgis_algorithm" not in CORE_FLOOR
    # There is no publish_layer in the floor and no publish_layer tool:
    # emission is automatic, so there is no "display this" intent to keep
    # always-visible, and a floor entry naming a tool that does not exist would
    # be a dead name the retrieval pool hands the model every turn.
    assert "publish_layer" not in CORE_FLOOR


@pytest.mark.parametrize("query", ["model the flood", "", "show me lightning", "asdfqwer", "   "])
@pytest.mark.parametrize("accrued", [None, "fresh", "seeded"])
def test_core_floor_always_subset(warm_index, query, accrued):
    a = None if accrued is None else (
        set() if accrued == "fresh" else {"compute_cross_section"}
    )
    res = retrieve_visible_tools(query, a, DEFAULT_K)
    assert CORE_FLOOR <= res


def test_never_hide_mid_task(warm_index):
    accrued = {"telemac_dye_release", "compute_cross_section", "probe_point"}
    # a query about something UNRELATED to the accrued tools.
    res = retrieve_visible_tools("show me the lightning over the storm", accrued, DEFAULT_K)
    assert "probe_point" in res
    assert not {"telemac_dye_release", "compute_cross_section"} & res


def test_called_tools_only_add(warm_index):
    accrued: set[str] = set()
    r1 = retrieve_visible_tools("fetch the elevation DEM", accrued, DEFAULT_K)
    # the Case grows: a tool dispatched this session.
    accrued.add("probe_point")
    accrued.add("restyle_layer")
    r2 = retrieve_visible_tools("fetch the elevation DEM", accrued, DEFAULT_K)
    # everything the Case accrued is visible; nothing accrued left the set.
    assert accrued <= r2
    assert "probe_point" not in r1 and "probe_point" in r2


def test_a_data_source_a_case_accrued_is_never_declared_again(warm_index):
    res = retrieve_visible_tools("show me the lightning over the storm", {"usgs.three_dep.one_3_arcsec", "probe_point"}, DEFAULT_K)
    assert "probe_point" in res and "usgs.three_dep.one_3_arcsec" not in res


def test_deterministic(warm_index):
    accrued = {"probe_point"}
    r1 = retrieve_visible_tools("show me the lightning over the storm", accrued, DEFAULT_K)
    r2 = retrieve_visible_tools("show me the lightning over the storm", accrued, DEFAULT_K)
    assert r1 == r2


def test_k_clamps_high(warm_index):
    res = retrieve_visible_tools("fetch radar reflectivity precipitation", None, 1000)
    discovered = res - set(CORE_FLOOR)
    assert len(discovered) <= MAX_K


def test_k_clamps_low_and_bad(warm_index):
    assert CORE_FLOOR <= retrieve_visible_tools("fetch radar", None, 0)
    assert CORE_FLOOR <= retrieve_visible_tools("fetch radar", None, -5)
    assert CORE_FLOOR <= retrieve_visible_tools("fetch radar", None, "garbage")  # type: ignore[arg-type]


def _pool_hidden_names() -> set[str]:
    """Registered pool-HIDDEN names: ``tier=internal`` only.

    An internal tool is never model-facing, carries no corpus and must NOT appear in
    the fail-open dump."""
    import trid3nt_server.main as _m

    _m._import_tools_registry()
    from trid3nt.tools import TOOL_REGISTRY as _full

    return {
        n for n, e in _full.items()
        if getattr(e.metadata, "tier", "general") in ("internal",)
    }


def _assert_full_failopen(res):
    from trid3nt.entries import CATALOGS

    full = _full_registry_names() - _pool_hidden_names()
    assert full <= res, f"fail-open dropped: {sorted(full - res)}"
    assert not any(set(catalog) & res for catalog in CATALOGS.values()), "fail-open declared an entry"
    assert not (_pool_hidden_names() & res), (
        f"fail-open leaked pool-hidden internal tools: {sorted(_pool_hidden_names() & res)}"
    )


def test_fail_open_on_discovery_error(warm_index, monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("synthetic discovery fault")

    monkeypatch.setattr(trmod, "ranked_docs", _boom)
    _assert_full_failopen(retrieve_visible_tools("show me the lightning", None, DEFAULT_K))


def test_fail_open_on_cold_index(monkeypatch):
    monkeypatch.setattr(dd.retrieval, "_INDEX", None)  # simulate not-yet-warmed
    _assert_full_failopen(retrieve_visible_tools("show me the lightning", None, DEFAULT_K))


def test_a_message_that_matches_nothing_gets_the_floor_and_the_called_tools(warm_index, monkeypatch):
    monkeypatch.setattr(trmod, "retrieve_matched_tools", lambda *a, **k: [])
    res = retrieve_visible_tools("zzqqxx-nomatch", {"probe_point"}, DEFAULT_K)
    assert res == set(CORE_FLOOR) | {"probe_point"}


def test_cold_index_never_builds_on_hot_path(monkeypatch):
    """The hot path must NOT trigger a cold index build (which blocks on a model
    load); a cold _INDEX must fail-open without calling _get_index/_build_index."""
    monkeypatch.setattr(dd.retrieval, "_INDEX", None)
    called = {"build": 0}
    monkeypatch.setattr(dd, "_get_index", lambda *a, **k: called.__setitem__("build", called["build"] + 1))
    monkeypatch.setattr(dd, "_build_index", lambda *a, **k: called.__setitem__("build", called["build"] + 1))
    res = retrieve_visible_tools("show me the lightning", None, DEFAULT_K)
    assert called["build"] == 0  # never built on the hot path
    _assert_full_failopen(res)


def test_empty_query_returns_floor_only(warm_index):
    assert retrieve_visible_tools("   ", None, DEFAULT_K) == set(CORE_FLOOR)
    accrued = {"probe_point"}
    res = retrieve_visible_tools("", accrued, DEFAULT_K)
    assert res == accrued | set(CORE_FLOOR)
    assert set(TOOL_REGISTRY) - res  # full registry NOT dumped


_RECALL_FIXTURE = [
    ("get the elevation DEM for this area", "find_sources"),
    ("geocode this city to a bounding box", "geocode_location"),
    ("how much does incoming swell amplify inside this harbour basin",
     "artemis_harbor_agitation"),
    ("how far downstream does a dye spill travel in this river",
     "telemac_dye_release"),
    ("where does the water table stand between the streams of this basin",
     "modflow_water_table"),
    ("where does the dissolved plume from this release go in the groundwater",
     "modflow_plume"),
    ("tsunami inundation at Copalis Beach", "geoclaw_tsunami_inundation"),
    ("how far inland would a Cascadia tsunami reach", "geoclaw_tsunami_inundation"),
    ("storm surge from Hurricane Ike at Galveston", "geoclaw_storm_surge"),
    ("how high would the surge get from a hurricane", "geoclaw_storm_surge"),
    ("compute slope in degrees from the DEM on the map", "native:slope"),
    ("buffer these vector features by a distance", "native:buffer"),
    ("what telemac keyword controls the bottom friction law", "help"),
    ("change the fill distance", "set_config"),
    ("set a setting", "set_config"),
    ("which setting controls how far the bed fill searches", "help"),
    ("read every raster on this case at this spot", "probe_point"),
    ("put these two runs on the same colour scale so I can compare them",
     "restyle_layer"),
    ("which stream does each lake drain into",
     "mark_lake_outlets"),
    ("tag the flowlines that start at a lake outlet with the lake they receive from",
     "mark_lake_outlets"),
    ("route the river without its braided side channels",
     "drop_minor_divergences"),
    ("make the stream network dendritic so every line flows into one line",
     "drop_minor_divergences"),
    ("fill the holes in this bathymetry raster by interpolation", "interpolate_surface"),
    ("interpolate the nodata gaps of the bed up to 50 pixels from a measured cell", "interpolate_surface"),
    ("merge the survey raster with the DEM, the survey winning where it measured", "merge_surfaces"),
    ("combine these two bathymetry rasters into one surface in this order", "merge_surfaces"),
    ("turn sand silt and clay percent into Green-Ampt hydraulic conductivity and wetting front suction",
     "green_ampt_parameters"),
    ("which USDA texture class is each soil cell and what are its infiltration parameters",
     "green_ampt_parameters"),
    ("how much of the storm infiltrates into the soil by Green-Ampt and how much runs off the catchment",
     "telemac_rain_on_soil"),
    ("rainfall runoff from the soil texture's conductivity and suction instead of a curve number",
     "telemac_rain_on_soil"),
    ("outlet hydrograph for a design storm falling on the catchment a pour point drains, rain-on-grid overland flow", "telemac_rain_on_grid"),
    ("drive the runoff from the real hourly rainfall record of a past storm rather than a design storm", "telemac_rain_on_grid"),
    ("outlet hydrograph from a past storm's real rainfall infiltrating by Green-Ampt into SoilGrids soil", "telemac_rain_on_soil"),
    ("calibrate this groundwater model against the measured well levels", "calibrate"),
    ("tune the run's parameters so it matches what was measured", "calibrate"),
]

#: A question in a data source's own words: it routes to the door, and the door's query names the source.
_SOURCE_RECALL_FIXTURE = [
    ("show me the lightning over this storm from GOES", "noaa.goes.glm"),
    ("total cloud cover over this lake from the GOES satellite cloud mask", "noaa.goes.abi_l2_acmc"),
    ("fetch high resolution aerial imagery for this area", "usda.naip"),
    ("get the NOAA SIFT unit sources for a tsunami earthquake scenario", "noaa.pmel.sift_unit_sources"),
    ("the USGS slip model of the 2011 Tohoku earthquake by event id", "usgs.comcat.finite_fault"),
    ("how much did each patch of the fault slip in the Kamchatka 2025 earthquake", "usgs.comcat.finite_fault"),
    ("USGS moment tensor nodal planes and scalar moment of the 2025 Kamchatka earthquake", "usgs.comcat.moment_tensor"),
    ("strike dip rake and centroid depth of a real earthquake by event id", "usgs.comcat.moment_tensor"),
    ("where did the 2025 Kamchatka earthquake start, its catalogue epicentre", "usgs.comcat.origin"),
    ("hypocentre depth and origin time of a real earthquake by ComCat event id", "usgs.comcat.origin"),
    ("what is mean high water above NAVD88 at the nearest tide station", "noaa.coops.datums"),
    ("find a CO-OPS station publishing both NAVD88 and MHW near this point", "noaa.coops.datums"),
    ("what are the depth, strike and dip of the Cascadia subduction interface", "usgs.slab2"),
    ("how deep is the subduction slab under this point for a hypothetical megathrust earthquake", "usgs.slab2"),
]


@pytest.mark.parametrize("query,want", _RECALL_FIXTURE)
def test_recall_surfaces_expected_tool(warm_index, query, want):
    res = retrieve_visible_tools(query, None, DEFAULT_K)
    from trid3nt.entries import CATALOGS
    import asyncio

    kind = next((kind for kind, catalog in CATALOGS.items() if want in catalog), None)
    if kind is None:
        assert want in res, f"recall miss: {want!r} not surfaced for {query!r}"
    else:
        assert want not in res
        rows = asyncio.run(dd.search_tools(query, top_k=8, kind=kind))["results"]
        assert want in {row["entry"] for row in rows}


@pytest.mark.parametrize("query,source", _SOURCE_RECALL_FIXTURE)
def test_a_source_question_routes_to_the_door_and_the_door_names_the_source(warm_index, query, source):
    import asyncio

    from trid3nt_harness.tools.search.find_sources.find_sources import find_sources

    assert "find_sources" in retrieve_visible_tools(query, None, DEFAULT_K)
    rows = asyncio.run(find_sources(query=query))["results"]
    assert source in [row["source"] for row in rows], f"{source!r} not among {[r['source'] for r in rows]}"


def _load_corpus():
    # Compose through the module's own loader (per-tool corpus.yaml tree, the
    # templates' search blocks and the residual) so the test never hardcodes the split.
    return dd._load_corpus()


def _full_registry_names() -> set[str]:
    """The FULL registry after the startup import path has run, so the coverage
    check is deterministic regardless of test order."""
    import trid3nt_server.main as _m

    _m._import_tools_registry()
    from trid3nt.tools import TOOL_REGISTRY as _full

    return set(_full)


def test_every_registered_tool_has_corpus_queries():
    from trid3nt.sources._router.registration import registered_spec_names

    corpus = _load_corpus()
    # Engine templates ARE required to have corpus queries -- their search
    # block (templates/<engine>/<template>.yaml, or engines/<engine>/entries.yaml)
    # is composed into the corpus. tier=internal (never model-facing) carries no corpus, and neither
    # does a data source: it is never ranked as a tool, its documents are named
    # find_sources, and the door's own pins cover it.
    missing = sorted(_full_registry_names() - _pool_hidden_names()
                     - registered_spec_names() - set(corpus))
    assert not missing, (
        "these registered tools have NO tool_query_corpus.yaml entry -- add 5-8 "
        f"routing queries each so retrieve_visible_tools can recall them: {missing}"
    )


def test_no_dead_corpus_keys():
    """A corpus key for a tool nothing registers is dead weight in the index.

    The exception is a DATA CLASS, which is its own index document routing to the
    match; the visible set is derived from the registry, so it never surfaces."""
    from trid3nt_contracts.coverage import DATA_CLASSES

    corpus = _load_corpus()
    from trid3nt.entries import CATALOGS

    dead = sorted(set(corpus) - _full_registry_names().union(*CATALOGS.values())
                  - set(DATA_CLASSES))
    assert not dead, (
        f"tool_query_corpus.yaml has keys for non-registered tools (prune them): {dead}"
    )


def test_every_corpus_entry_meets_query_floor():
    corpus = _load_corpus()
    thin = {t: len(q) for t, q in corpus.items() if len(q) < 5}
    assert not thin, f"corpus entries below the 5-query recall floor: {thin}"


def test_every_source_has_discovery_text():
    from trid3nt.entries import CATALOGS

    corpus = _load_corpus()
    missing = [name for name, entry in CATALOGS["source"].items()
               if not (getattr(entry.fn, "__doc__", "") or corpus.get(name))]
    assert not missing, f"sources without discovery text: {missing}"


def _three_channel_index():
    from types import SimpleNamespace

    import numpy as np

    class _Bm25:
        def get_scores(self, _tokens):
            return [0.5, 1.0, 0.0]

    return SimpleNamespace(
        tool_names=["alpha_x", "beta_y", "gamma_z"], bm25=_Bm25(),
        dense_matrix=np.eye(3, dtype="float32"),
        dense_encode_fn=lambda _texts: np.array([[1.0, 0.0, 0.5]], dtype="float32"),
        backend_name="hashed", descriptions=["a", "b", "c"],
        synthetic_queries=[[], [], []])


def test_the_one_ranking_fuses_every_channel_and_lifts_the_lexical_champion():
    """Fused alone, alpha (BM25 second, dense first) edges beta (BM25 first, dense
    last); the champion's one bonus puts beta first, and gamma, ranked by the dense
    channel only, is still in the list."""
    fused = trmod.ranked_docs("zzz", _three_channel_index())
    assert [doc for doc, _ in fused] == [1, 0, 2]


@pytest.mark.asyncio
async def test_search_tools_orders_its_results_by_the_one_ranking(monkeypatch):
    index = _three_channel_index()
    monkeypatch.setattr(dd, "_get_index", lambda: index)
    out = await dd.search_tools("zzz", top_k=3)
    assert [r["tool_name"] for r in out["results"]] == ["beta_y", "alpha_x", "gamma_z"]
    from trid3nt.assist import retrieval
    monkeypatch.setattr(retrieval, "ranked_docs", lambda _q, _i: [(2, 0.3), (0, 0.2), (1, 0.1)])
    out = await dd.search_tools("zzz", top_k=3)
    assert [r["tool_name"] for r in out["results"]] == ["gamma_z", "alpha_x", "beta_y"]
