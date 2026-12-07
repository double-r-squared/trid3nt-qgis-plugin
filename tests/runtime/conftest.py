"""Synthetic offline catalog item responses for tests outside the query tests."""
import pytest
from shapely.geometry import box


@pytest.fixture(autouse=True)
def offline_catalog_items(monkeypatch):
    from trid3nt.sources import catalog
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, '_query_items', lambda spec, bounds: ([box(*bounds)], [], []))
    monkeypatch.setattr(catalog, '_manifest_items', lambda directory, name: ([box(-180, -85, 180, 85)], []))
    yield
    catalog._item_cache.clear()
