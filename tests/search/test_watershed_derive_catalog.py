"""The watershed derives are registered and discoverable without a model call."""

from __future__ import annotations

import trid3nt_server.main as _main
from trid3nt_harness.tools.search.search_tools import search_tools as dd
import asyncio

EXPECTED_DERIVES = {"condition_dem", "delineate_watershed"}


def test_watershed_derives_register_in_the_routine_catalog():
    _main._import_tools_registry()
    from trid3nt.tools import TOOL_REGISTRY

    from trid3nt.entries import CATALOGS

    routines = CATALOGS["routine"]
    assert EXPECTED_DERIVES <= set(routines)
    assert EXPECTED_DERIVES.isdisjoint(TOOL_REGISTRY)
    for name in EXPECTED_DERIVES:
        assert callable(routines[name].fn)
        assert routines[name].metadata.source_class is None


def test_watershed_derives_surface_in_model_free_top8():
    dd._get_index()
    from trid3nt_harness.tools.search.search_tools.search_tools import _load_corpus

    corpus = _load_corpus()
    for name in EXPECTED_DERIVES:
        assert len(corpus[name]) >= 5
        assert any(name in {row["entry"] for row in asyncio.run(dd.search_tools(query, 8, kind="routine"))["results"]}
                   for query in corpus[name])
