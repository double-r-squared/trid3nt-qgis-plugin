"""The declared operations are searchable within their choice scope."""
from trid3nt.entries import CATALOGS
from trid3nt.assist.search import search
from trid3nt.assist import retrieval

EXPECTED = {"condition_dem", "delineate_watershed"}


def test_catalog_and_rank(monkeypatch):
    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    index = retrieval._get_entry_index("routine")
    assert EXPECTED <= set(CATALOGS["routine"])
    for name in EXPECTED:
        phrases = index.synthetic_queries[index.tool_names.index(name)]
        assert phrases
        assert any(name in {row["name"] for row in search("algorithms", phrase, limit=8)}
                   for phrase in phrases)
