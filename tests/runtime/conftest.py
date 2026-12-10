"""Synthetic offline catalog item responses for tests outside the query tests."""
import pytest
from shapely.geometry import box


@pytest.fixture(autouse=True)
def offline_catalog_items(monkeypatch):
    from trid3nt.sources import catalog
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, '_query_items', lambda spec, bounds: ([box(*bounds)], [], []))
    yield
    catalog._item_cache.clear()
