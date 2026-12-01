"""The watershed derives are registered and discoverable without a model call."""

from __future__ import annotations

import trid3nt_server.main as _main
from trid3nt_harness.tools.search.search_tools import search_tools as dd
from trid3nt_harness.tools.search.tool_retrieval import retrieve_visible_tools

EXPECTED_DERIVES = {"condition_dem", "delineate_watershed"}


def test_watershed_derives_register_as_callable_tools():
    _main._import_tools_registry()
    from trid3nt.tools import TOOL_REGISTRY

    assert EXPECTED_DERIVES <= set(TOOL_REGISTRY)
    for name in EXPECTED_DERIVES:
        assert callable(TOOL_REGISTRY[name].fn)
        assert TOOL_REGISTRY[name].metadata.source_class is None


def test_watershed_derives_surface_in_model_free_top8():
    dd._get_index()
    from trid3nt_harness.tools.search.search_tools.search_tools import _load_corpus

    corpus = _load_corpus()
    for name in EXPECTED_DERIVES:
        assert len(corpus[name]) >= 5
        assert any(name in retrieve_visible_tools(query, None, 8) for query in corpus[name])
