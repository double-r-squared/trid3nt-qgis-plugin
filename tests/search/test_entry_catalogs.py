"""Catalog entries are searched as entries, never declared as model tools."""
from trid3nt import help
from trid3nt.entries import CATALOGS
from trid3nt_server.server.dispatch.helpers import _default_declarable_registry


def test_catalog_entries_stay_out_of_declarations():
    from trid3nt_harness.model.adapters.adapter import build_tool_declarations

    names = set().union(*CATALOGS.values())
    tools = _default_declarable_registry()
    assert {"search", "pick", "help"} <= tools.keys()
    assert not names.intersection(decl.name for decl in build_tool_declarations(tools))


def test_help_reads_all_kinds_and_dictionary():
    assert help("telemac_dye_release")["kind"] == "template"
    assert help("source:geocode_location")["parameters"]["query"]["required"]
    assert help("routine:condition_dem")["operation"]["primary"]["form"] == "raster"
    assert help("qgis:native:slope")["operation"]["output"] == {"form": "raster", "classes": ["slope"], "geometry": None}
    assert help("native:buffer")["operation"]["output"]["geometry"] == "polygon"
    assert help("module:telemac2d", keyword="FRICTION COEFFICIENT")["entry"]
    assert help("settings", keyword="AUTO")["entry"]
