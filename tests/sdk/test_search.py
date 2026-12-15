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


def test_each_mesh_template_is_catalogued_and_ranks_for_its_queries():
    from trid3nt.entries import CATALOGS
    from trid3nt.entry_rows import MESH_TEMPLATES
    from trid3nt.templates import document

    assert set(MESH_TEMPLATES) <= set(CATALOGS["template"])
    for name in MESH_TEMPLATES:
        assert CATALOGS["template"][name].fn
        for query in document(name).search.queries:
            assert name in [row["name"] for row in search("templates", query, limit=8)]


def test_template_search_scoped_to_model_masks_other_kinds(tmp_path):
    from trid3nt import case
    from trid3nt.entry_rows import MESH_TEMPLATES

    model = case(tmp_path).model("artemis_harbor_agitation")
    rows = search("templates", "nested coast shoreline mesh", context={"on": model}, limit=100)
    assert rows and all(row["name"] in MESH_TEMPLATES for row in rows)
    assert "nested_coast" not in {row["name"] for row in rows}
    assert "coast" in {row["name"] for row in rows}

    path = tmp_path / "case.py"
    path.write_text(f"from trid3nt import case\nc = case({str(tmp_path)!r})\n"
                    "m = c.model('artemis_harbor_agitation')\n")
    with case(tmp_path).bound():
        implicit = search("templates", "coastal shoreline mesh", limit=100)
    assert implicit and all(row["name"] in MESH_TEMPLATES for row in implicit)


def test_template_search_in_a_case_without_a_model_shows_both_heads(tmp_path):
    from trid3nt import case
    from trid3nt.entry_rows import MESH_TEMPLATES

    c = case(tmp_path)
    (tmp_path / "case.py").write_text(f"from trid3nt import case\nc = case({str(tmp_path)!r})\n")
    with c.bound():
        rows = search("templates", "coastal wave model mesh", limit=100)
    names = {row["name"] for row in rows}
    assert names & set(MESH_TEMPLATES)
    assert names - set(MESH_TEMPLATES)


def test_mesh_rank_is_written_as_name_and_comment(tmp_path):
    from trid3nt import case
    from trid3nt.assist.source import Source

    c = case(tmp_path)
    path = tmp_path / "case.py"
    path.write_text(f"from trid3nt import case\nc = case({str(tmp_path)!r})\n"
                    "m = c.model('artemis_harbor_agitation')\nm.mesh = c.mesh(1)\n")
    with c.bound():
        rows = search("templates", "coastal water shoreline triangle mesh", context={"on": "m"})
        assert rows[0]["name"] in ("coast", "channel", "triangles")
        original = path.read_bytes()
        source = Source(path, original, original)
        model = source.model()
        source.fold_mesh(model.mesh)
        source.write()
        written = path.read_text()
        assert f"c.mesh({rows[0]['name']!r})  # rank 1 of {len(rows)}:" in written
        replay = Source(path, path.read_bytes(), path.read_bytes())
        replay.fold_mesh(replay.model().mesh)
        assert replay.body.decode() == written


def test_mesh_operation_catalog_and_query_rank(tmp_path):
    import yaml
    from pathlib import Path
    from trid3nt import case
    from trid3nt.mesh.meshers import get_mesher, op_names
    from trid3nt.assist.search import _mesh_index

    _mesh_index.cache_clear()
    mesh = case(tmp_path).mesh("coast")
    path = Path(__file__).resolve().parents[2] / "trid3nt/mesh/meshers/om2d_discovery.yaml"
    entries = yaml.safe_load(path.read_text())
    expected = {
        "bathymetric_gradient_sizing_function", "compute_minimum", "distance_sizing_from_line_function",
        "distance_sizing_from_point_function", "distance_sizing_function", "enforce_mesh_size_bounds_elevation",
        "feature_sizing_function", "multiscale_sizing_function", "wavelength_sizing_function",
        "enforce_mesh_gradation", "delete_boundary_faces", "delete_exterior_faces",
        "delete_faces_connected_to_one_face", "delete_interior_faces", "fix_mesh", "laplacian2",
        "make_mesh_boundaries_traversable", "mesh_clean", "identify_ocean_boundary_sections",
        "set_region_size", "set_rim_size", "set_bed", "set_boundary_roles",
    }
    assert set(op_names(get_mesher("om2d"))) == set(entries) == expected
    for name, entry in entries.items():
        assert entry["summary"] and len(entry["queries"]) >= 3
        for query in entry["queries"]:
            assert name in [row["name"] for row in search("algorithms", query, context={"on": mesh})]
    triangle = case(tmp_path).mesh("triangles")
    results = search("algorithms", "refine mesh by distance from shoreline", context={"on": triangle}, limit=100)
    assert {row["name"] for row in results} <= set(op_names(get_mesher("triangle")))
    assert "distance_sizing_function" not in {row["name"] for row in results}


def test_mesh_operation_rank_and_pick_insert_by_phase(tmp_path, monkeypatch):
    from trid3nt import case, pick
    from trid3nt.assist.search import _mesh_index
    from trid3nt.assist.source import Source
    from trid3nt.workspace.model import Form, Result
    from trid3nt.workspace import runner

    _mesh_index.cache_clear()
    c = case(tmp_path)
    path = tmp_path / "case.py"
    path.write_text(f"from trid3nt import case\nc = case({str(tmp_path)!r})\n"
                    "m = c.model('artemis_harbor_agitation')\nm.mesh = c.mesh('coast')\n")
    def stub(coro):
        coro.close()
        return Result(form=Form({}, False))

    monkeypatch.setattr(runner, "blocking", stub)
    with c.bound():
        rows = search("algorithms", "coarsen mesh away from shore", context={"on": "m.mesh"})
        row = next(item for item in rows if item["name"] == "distance_sizing_function")
        pick({"search": rows.handle, "k": row["k"], "on": "m.mesh", "values": {"rate": 0.15}})
        text = path.read_text()
        assert text.index(".pipe('feature_sizing_function')") < text.index(".pipe('distance_sizing_function'") < text.index(".pipe('set_rim_size')")
        assert f"# rank {row['k']} of {len(rows)}:" in text
        source = Source(path, path.read_bytes(), path.read_bytes())
        source.fold_mesh(source.model().mesh)
        assert source.body.decode() == text
        found = c.mesh("coast").find("coarsen mesh away from shore")
        picked = found.pipe(next(item["k"] for item in found.rows if item["name"] == "distance_sizing_function"), rate=0.15)
        names = [op.fn for op in picked.recipe.ops]
        assert names.index("feature_sizing_function") < names.index("distance_sizing_function") < names.index("set_rim_size")
        picked_directly = c.mesh("coast").pipe(next(item["k"] for item in found.rows
                                                   if item["name"] == "distance_sizing_function"), rate=0.15)
        assert picked_directly.recipe.to_json() == picked.recipe.to_json()


def test_mesh_find_rank_rewrites_to_name_and_replays(tmp_path):
    from trid3nt import case
    from trid3nt.assist.search import _mesh_index
    from trid3nt.assist.source import Source

    _mesh_index.cache_clear()
    c = case(tmp_path)
    path = tmp_path / "case.py"
    path.write_text(f"from trid3nt import case\nc = case({str(tmp_path)!r})\n"
                    "m = c.model('artemis_harbor_agitation')\n"
                    "m.mesh = c.mesh('coast').find('coarsen mesh away from shore').pipe(1, rate=0.15)\n")
    with c.bound():
        source = Source(path, path.read_bytes(), path.read_bytes())
        model = source.model()
        source.fold_mesh(model.mesh)
        written = source.body
        assert b".pipe('distance_sizing_function', rate=0.15)  # rank 1 of" in written
        source.fold_mesh(source.model().mesh)
        assert source.body == written
