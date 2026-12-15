"""Source declarations stay in their catalog and out of tool schemas."""
from trid3nt.entries import CATALOGS
from trid3nt.runtime.match import covered_sources
from trid3nt_server.server.dispatch.helpers import _default_declarable_registry


def test_covered_sources_are_catalog_entries():
    assert set(covered_sources()) <= set(CATALOGS["source"])
    assert set(CATALOGS["source"]).isdisjoint(_default_declarable_registry())
