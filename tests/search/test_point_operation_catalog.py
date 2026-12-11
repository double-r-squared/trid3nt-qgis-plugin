"""The point operations are registered and discoverable without a model call."""

from __future__ import annotations

import asyncio

import trid3nt_server.main as _main
from trid3nt_harness.tools.search.search_tools import search_tools as dd

EXPECTED = {"grid_points", "join_by_key"}


def test_point_operations_register_in_the_routine_catalog_and_in_no_tool_registry():
    _main._import_tools_registry()
    from trid3nt.entries import CATALOGS
    from trid3nt.tools import TOOL_REGISTRY

    routines = CATALOGS["routine"]
    assert EXPECTED <= set(routines) and EXPECTED.isdisjoint(TOOL_REGISTRY)
    for name in EXPECTED:
        assert callable(routines[name].fn) and routines[name].metadata.source_class is None


def test_point_operations_surface_in_the_model_free_top8_of_the_routine_scope():
    dd._get_index()
    from trid3nt_harness.tools.search.search_tools.search_tools import _load_corpus

    corpus = _load_corpus()
    for name in EXPECTED:
        assert len(corpus[name]) >= 5
        assert any(name in {row["entry"] for row in asyncio.run(dd.search_tools(query, 8, kind="routine"))["results"]}
                   for query in corpus[name])
