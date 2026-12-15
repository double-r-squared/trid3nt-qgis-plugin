"""THE LIBRARY over HTTP: the listing, the search, and the route table itself.

Offline against the live registries: every registered tool reaches the listing
under a subsystem, every row reaches it under its own class and kind
with its fetcher beside it, the search answers off the same BM25 corpus the
model routes on, and the dispatcher's 404/405/OPTIONS arms hold."""

from __future__ import annotations

import pytest

from door_client import drive

from trid3nt_server.server.protocol.http import library as door


def _get(path: str) -> tuple:
    return ("GET", path, None)


def _drive(spec: tuple):
    return drive(*spec)


def _status(out) -> int:
    return out.status


def _body_json(out) -> dict:
    return out.json()


@pytest.fixture
def listing():
    return door.build_library_payload(use_cache=False)


def test_every_registered_tool_is_listed_once(listing):
    """The listing is the registry: no tool missing, none listed twice."""
    from trid3nt.tools import TOOL_REGISTRY

    from trid3nt.entries import CATALOGS

    items = [t for sub in listing["subsystems"] for t in sub["tools"]]
    listed = [t["name"] for t in items if "kind" not in t]
    assert sorted(listed) == sorted(TOOL_REGISTRY)
    assert len(listed) == len(set(listed))
    assert listing["tool_count"] == len(TOOL_REGISTRY)
    assert {kind: {item["name"] for item in rows} for kind, rows in listing["catalogs"].items()} == {
        kind: set(catalog) for kind, catalog in CATALOGS.items()
    }
    assert listing["entry_count"] == sum(map(len, CATALOGS.values()))


def test_a_tool_carries_the_name_a_run_takes_and_its_docstring(listing):
    """A row is enough to run the tool and to read what it does."""
    templates = next(s for s in listing["subsystems"] if s["name"] == "templates")
    row = next(t for t in templates["tools"]
               if t["name"] == "artemis_harbor_agitation")
    assert row["description"].strip()
    assert row["facts"]["tier"] == "template"


def test_subsystems_are_named_and_ordered(listing):
    """Templates lead and fetchers follow, and no tool falls to ``other``."""
    names = [s["name"] for s in listing["subsystems"]]
    assert names[:2] == ["templates", "fetchers"]
    assert "other" not in names


def test_every_row_is_listed_under_its_own_class_and_kind(listing):
    """No row without a class, and the fetcher is named beside it."""
    from trid3nt.runtime.match import sources_with_coverage

    declared = sorted((name, str(row.data_class), str(row.kind))
                      for name, row in sources_with_coverage())
    listed = sorted(
        (row["fetcher"], cls["name"], kind["name"])
        for cls in listing["classes"]
        for kind in cls["kinds"]
        for row in kind["rows"]
    )
    assert listed == declared


def test_a_data_row_carries_its_cell_window_and_datum(listing):
    """The facts a slot's match sorts on are the facts the reader sees."""
    rows = [row for cls in listing["classes"] for kind in cls["kinds"]
            for row in kind["rows"]]
    tides = next(r for r in rows if r["fetcher"] == "noaa.coops.tides"
                 and r["name"] == "product=water_level")
    assert tides["facts"]["records"] == "per instant"
    assert tides["facts"]["datum"] == "MLLW"
    assert tides["facts"]["cadence"]
    grid = next(r for r in rows if r["facts"].get("cell_m"))
    assert isinstance(grid["facts"]["cell_m"], (int, float))


def test_two_rows_of_one_fetcher_are_named_by_what_they_are_asked_for(listing):
    """A fetcher serving one class twice is two rows a reader can tell apart."""
    rows = [row for cls in listing["classes"] if cls["name"] == "water level series"
            for kind in cls["kinds"] for row in kind["rows"]
            if row["fetcher"] == "noaa.coops.tides"]
    assert sorted(r["name"] for r in rows) == [
        "product=predictions", "product=water_level"]


def test_listing_route_serves_the_payload():
    out = _drive(_get("/api/library"))
    assert _status(out) == 200
    assert _body_json(out)["subsystems"]


def test_search_route_answers_both_facets_from_one_ask():
    """One query reaches the tools the model would rank and the rows of the
    class it names -- the only way a covered source is reached at all."""
    out = _drive(_get("/api/library/search?q=tide+gauge+water+level"))
    assert _status(out) == 200
    payload = _body_json(out)
    assert payload["query"] == "tide gauge water level"
    kinds = {hit["kind"] for hit in payload["hits"]}
    assert {"tool", "row", "source"} <= kinds
    rows = [h for h in payload["hits"] if h["kind"] == "row"]
    assert {h["group"] for h in rows} >= {"water level series / measured"}
    assert "noaa.coops.tides" in {h["fetcher"] for h in rows}
    for hit in payload["hits"]:
        assert hit["name"]
        if hit["kind"] == "row":
            assert hit["fetcher"]
            assert " / " in hit["group"]
            assert "score" not in hit


def test_the_rows_of_a_named_class_lead_the_ranked_tools():
    """An ask that names a class lists its rows before matching entries."""
    kinds = [h["kind"] for h in _body_json(_drive(_get("/api/library/search?q=bathymetry")))["hits"]]
    assert kinds[0] == "row" and "source" in kinds
    assert kinds == sorted(kinds, key=lambda kind: kind != "row")


def test_a_class_the_ask_never_names_brings_no_rows():
    """The row half is the class the ask names, not every row there is."""
    payload = _body_json(_drive(_get("/api/library/search?q=water+level")))
    named = {h["group"].split(" / ")[0] for h in payload["hits"]
             if h["kind"] == "row"}
    assert "fuels" not in named
    assert "water level series" in named


def test_search_can_be_scoped_to_one_entry_kind():
    response = _drive(_get("/api/library/search?q=artemis_harbor_agitation&kind=template"))
    hits = _body_json(response)["hits"]
    assert hits[0]["name"] == "artemis_harbor_agitation"
    assert {hit["kind"] for hit in hits} == {"template"}
    assert _status(_drive(_get("/api/library/search?q=elevation&kind=unknown"))) == 400


def test_the_class_index_is_built_once_however_many_asks(monkeypatch):
    """The search reads its rows off the cached listing, never a fresh walk."""
    from trid3nt.runtime import match

    walked = []
    real = match.sources_with_coverage
    monkeypatch.setattr(match, "sources_with_coverage",
                        lambda: walked.append(1) or real())
    monkeypatch.setattr(door, "_LIBRARY_CACHE", None)
    for _ in range(3):
        payload = _body_json(_drive(_get("/api/library/search?q=water+level")))
        assert any(h["kind"] == "row" for h in payload["hits"])
    assert len(walked) == 1


def test_search_with_no_query_answers_no_hits():
    """An empty ask is not the whole library; the listing route serves that."""
    payload = _body_json(_drive(_get("/api/library/search")))
    assert payload == {"query": "", "hits": []}


def test_unknown_path_is_404_and_a_known_path_under_a_bad_method_is_405():
    assert _status(_drive(_get("/api/nothing-here"))) == 404
    out = _drive(("PUT", "/api/library", None))
    assert _status(out) == 405


def test_preflight_is_204_with_the_cors_headers():
    out = _drive(("OPTIONS", "/api/library", None))
    assert _status(out) == 204
    assert out.headers["Access-Control-Allow-Origin"] == "*"


def test_a_route_fault_answers_that_route_s_one_message(monkeypatch):
    """No route hand-writes a 500; the table's failure message is the body."""
    def _boom(**_kwargs):
        raise RuntimeError("registry exploded")

    monkeypatch.setattr(door, "build_library_payload", _boom)
    out = _drive(_get("/api/library"))
    assert _status(out) == 500
    assert _body_json(out) == {"error": "library listing failed"}


def test_every_declared_credential_is_listed_once_with_no_key_material(listing):
    """The keys form's names are the library's: one per credential a row
    declares, carrying its label and env var and nothing else."""
    from trid3nt.credentials.resolver import keyed_credentials

    listed = listing["credentials"]
    assert [c["name"] for c in listed] == sorted(keyed_credentials())
    assert listed, "no keyed row declares a credential"
    for row in listed:
        assert set(row) == {"name", "label", "env_var"}
        assert row["env_var"].startswith("TRID3NT_")


def test_the_settings_door_no_longer_serves_a_second_catalog():
    out = _drive(_get("/api/tool-catalog"))
    assert _status(out) == 404


def test_the_settings_door_lists_every_setting_with_the_level_it_resolves_at(user_settings):
    from door_client import drive

    user_settings(FILL_MAX_DISTANCE=250)
    answer = drive("GET", "/api/settings")
    assert answer.status == 200
    rows = {row["name"]: row for row in answer.json()["settings"]}
    assert rows["FILL_MAX_DISTANCE"]["value"] == 250 and rows["FILL_MAX_DISTANCE"]["level"] == "user"
    assert rows["FILL_MAX_DISTANCE"]["default"] == 100 and rows["FILL_MAX_DISTANCE"]["bounds"][0] == 1.0
    assert rows["MERGE_BUFFER_CELLS"]["level"] == "default" and rows["MERGE_BUFFER_CELLS"]["source"]


def test_the_settings_door_names_the_retrieval_backend_the_index_was_built_with(monkeypatch):
    from door_client import drive
    from trid3nt.assist import retrieval

    class _Index:
        backend_name = "sentence_transformers"

    monkeypatch.setattr(retrieval, "_INDEX", _Index())
    assert drive("GET", "/api/settings").json()["retrieval_backend"] == "sentence_transformers"
    class _Lexical:
        backend_name = None

    monkeypatch.setattr(retrieval, "_INDEX", _Lexical())
    assert drive("GET", "/api/settings").json()["retrieval_backend"] == "lexical"
    monkeypatch.setattr(retrieval, "_INDEX", None)
    assert drive("GET", "/api/settings").json()["retrieval_backend"] is None


@pytest.mark.asyncio
async def test_class_search_keeps_rows_ahead_of_matching_entries_without_a_tool_match(monkeypatch):
    from trid3nt.assist import retrieval

    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    hits = (await door.build_library_search("bathymetry"))["hits"]
    kinds = [hit["kind"] for hit in hits]
    assert kinds[0] == "row" and "source" in kinds
    assert kinds == sorted(kinds, key=lambda kind: kind != "row")
