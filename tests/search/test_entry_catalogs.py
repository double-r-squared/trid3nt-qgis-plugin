import pytest

from trid3nt import find, help
from trid3nt.entries import CATALOGS
from trid3nt_harness.tools.search.search_tools import search_tools as discovery
from trid3nt_harness.tools.search.tool_retrieval import CORE_FLOOR, retrieve_visible_tools
from trid3nt_server.server.dispatch.helpers import _default_declarable_registry, _tool_names_from_search_result
from trid3nt_server.server.turn.engine import _union_pinned_tool


@pytest.mark.asyncio
async def test_catalog_entries_stay_out_of_all_declaration_paths(monkeypatch):
    from trid3nt_harness.model.adapters.adapter import build_tool_declarations

    names = set().union(*CATALOGS.values())
    tools = _default_declarable_registry()
    assert len(tools) == 12
    from trid3nt import qgis_headless

    assert {kind: len(records) for kind, records in CATALOGS.items()} == {
        "source": 141, "template": 32, "routine": 12, "qgis": len(qgis_headless.registry()["algorithms"])}
    assert not names.intersection(decl.name for decl in build_tool_declarations(tools))
    assert CORE_FLOOR <= tools.keys()

    from trid3nt.assist import retrieval
    monkeypatch.setattr(retrieval, "_INDEX", None)
    assert not names.intersection(retrieve_visible_tools("run a dye release", names))
    for name in ("telemac_dye_release", "interpolate_surface", "native:slope", "geocode_location"):
        assert _union_pinned_tool(name, tools, None) is tools
    result = await discovery.search_tools("how far downstream does a dye spill travel", kind="template")
    assert result["results"][0]["entry"] == "telemac_dye_release"
    assert _tool_names_from_search_result(result) == []


@pytest.mark.asyncio
async def test_to_datum_is_discoverable_for_elevation_rasters():
    terrain = {"form": "raster", "classes": ["terrain"]}
    result = await discovery.search_tools("convert an elevation raster to a vertical datum", kind="routine",
                                          upstream=terrain, destination=terrain, top_k=8)
    assert "to_datum" in [row["entry"] for row in result["results"]]
    assert help("routine:to_datum")["operation"]["output"]["form"] == "raster"


@pytest.mark.asyncio
async def test_to_elevation_is_discoverable_for_bathymetry_rasters():
    surface = {"form": "raster", "classes": ["bathymetry"]}
    result = await discovery.search_tools("convert depth below datum to elevation", kind="routine",
                                          upstream=surface, destination=surface)
    assert "to_elevation" in [row["entry"] for row in result["results"]]
    assert help("routine:to_elevation")["operation"]["output"]["form"] == "raster"


@pytest.mark.asyncio
async def test_compatible_routine_search_and_link_help_use_the_same_kinds():
    terrain = {"form": "raster", "classes": ["terrain"]}
    basin = {"form": "vector", "classes": ["hydrography"], "geometry": "polygon"}
    result = await discovery.search_tools("delineate a watershed from a DEM", kind="routine",
                                          upstream=terrain, destination=basin)
    assert [row["entry"] for row in result["results"]] == ["delineate_watershed"]
    assert {row["name"] for row in find("terrain").fetch("usgs.three_dep.one_3_arcsec").help()["operations"]} >= {
        "condition_dem", "delineate_watershed", "native:slope"}
    assert find("terrain").fetch(1).help() == {
        "output": {"form": "unknown", "classes": [], "geometry": None}, "operations": []}


def test_help_reads_all_kinds_and_dictionary():
    assert help("telemac_dye_release")["kind"] == "template"
    assert help("source:geocode_location")["parameters"]["query"]["required"]
    assert help("routine:condition_dem")["operation"]["primary"]["form"] == "raster"
    assert help("qgis:native:slope")["operation"]["output"] == {"form": "raster", "classes": ["slope"], "geometry": None}
    assert help("native:buffer")["operation"]["output"]["geometry"] == "polygon"
    assert help("module:telemac2d", keyword="FRICTION COEFFICIENT")["entry"]
    assert help("settings", keyword="AUTO")["entry"]


@pytest.mark.asyncio
async def test_every_declared_tool_has_a_top_eight_query():
    from trid3nt.tools import TOOL_REGISTRY

    corpus = discovery._load_corpus()
    for name in TOOL_REGISTRY:
        assert corpus.get(name), name
        for query in corpus[name]:
            result = await discovery.search_tools(query, top_k=8)
            if name in {row["tool_name"] for row in result["results"]}:
                break
        else:
            pytest.fail(f"No top-eight query for {name}.")
