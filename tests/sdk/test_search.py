"""Search stays within each declared catalog and accepts a compatible input port."""

import pytest

from trid3nt import help, search
from trid3nt.assist import retrieval
from trid3nt.assist.ports import Port
from trid3nt.errors import DeclarationError


@pytest.fixture(autouse=True)
def lexical(monkeypatch):
    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    retrieval._reset_index_for_tests()


def test_five_kinds_and_cold_index():
    asks = [("source", "terrain", {"window": "2020-01-01"}), ("templates", "dye release", {}),
            ("algorithms", "fill holes", {}), ("settings", "fill distance", {}),
            ("keywords", "bottom friction", {"module": "telemac2d"})]
    for kind, query, context in asks:
        rows = search(kind, query=query, context=context)
        assert rows and rows[0]["k"] == 1
        assert all({"k", "name", "what", "ready", "needs", "why"} <= row.keys() for row in rows)
        retrieval._reset_index_for_tests()
        assert search(kind, query=query, context=context) == rows
    assert search("templates", "dye release")[0]["name"] == "telemac_dye_release"
    assert search("settings", "fill distance")[0]["name"] == "FILL_MAX_DISTANCE"


def test_algorithm_input_is_enforced():
    from trid3nt.assist.connections import Need, candidates

    port = Port("raster", meaning=frozenset({"terrain"}))
    allowed = {chain[0].id for chain in candidates(Need(have=port)) if len(chain) == 1}
    rows = search("algorithms", "fill holes", context={"on": port})
    assert rows and all(row["name"] in allowed for row in rows)
    with pytest.raises(DeclarationError):
        search("algorithms", "fill holes", context={"on": "bed"})


def test_source_class_uses_coverage_and_reports_needs():
    rows = search("source", "terrain", context={"class": "terrain", "window": "2020-01-01"})
    assert rows and all(row["coverage"]["data_class"] == "terrain" for row in rows)
    assert all(row["ready"] or row["needs"] for row in rows)
    with pytest.raises(DeclarationError):
        search("source", "terrain", context={"class": "not-a-class"})


def test_source_request_reports_missing_values():
    rows = search("source", "flood zones", context={"place": [-90.2, 29.9, -90.0, 30.0]})
    row = next(row for row in rows if row["name"] == "fema.nfhl.flood_hazard_zones")
    assert row["ready"] and row["request"]["bbox"] == [-90.2, 29.9, -90.0, 30.0]
    row = search("source", "geocode_location", limit=1)[0]
    assert not row["ready"] and "query" in row["needs"]


def test_help_is_exact_and_does_not_search():
    assert help("source:usgs.three_dep.one_3_arcsec")["kind"] == "source"
    with pytest.raises(DeclarationError):
        help("source:usgs")
    with pytest.raises(TypeError):
        help("settings", query="fill")


def test_ranks_are_scoped_to_the_requested_catalog():
    from trid3nt.entries import CATALOGS

    templates = search("templates", "dye release")
    sources = search("source", "flood zones")
    algorithms = search("algorithms", "fill holes")
    assert "telemac_dye_release" in [row["name"] for row in templates[:8]]
    assert "fema.nfhl.flood_hazard_zones" in [row["name"] for row in sources[:8]]
    assert all(row["name"] in CATALOGS["template"] for row in templates)
    assert all(row["name"] in CATALOGS["source"] for row in sources)
    assert all(row["name"] in CATALOGS["routine"] or row["name"] in CATALOGS["qgis"] for row in algorithms)


def test_selection_uses_the_sdk_ranker_without_registration():
    from trid3nt.assist.selection import candidates

    expected = retrieval.rank_entries("template", "dye release")
    assert expected and [row.name for row in candidates("template", "dye release")] == expected
