"""Catalog searches rank declared coverage without excluding misses."""

import pytest
import yaml

from trid3nt.sources.catalog import index, search


def _record(root, name, rings, data_class="terrain", geometry="polygon"):
    path = root / name / "record.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({
        "id": name, "geometry": geometry,
        "types": [{"data_class": data_class, "provenance": "measured",
                   "extent": {"kind": "surface" if rings else "service"},
                   "footprint": rings, "window": {"series": False}}],
        "access": {"source_class": name, "shape": "vector-fgb",
                   "endpoints": {"data": {"url": "https://example.com"}},
                   "output": {"layer_type": "vector", "ext": "fgb"},
                   "cache": {"ttl_class": "static-30d"},
                   "payload_estimate": {"model": "bbox_area", "mb_per_sq_deg": 1}},
    }))
    return path


def _box(west, east):
    return [[[west, 0], [east, 0], [east, 1], [west, 1]]]


def test_fraction_and_filters(tmp_path):
    root, cache = tmp_path / "rows", tmp_path / "cache"
    _record(root, "full", _box(0, 10))
    _record(root, "partial", _box(0, 3))
    _record(root, "miss", _box(20, 21))
    _record(root, "undisclosed", None)
    _record(root, "other_type", _box(0, 10), "hydrography")
    _record(root, "other_geometry", _box(0, 10), geometry="line")
    table = index(root=root, cache_dir=cache)
    rows = search((0, 0, 10, 1), "terrain", "polygon", table=table)
    assert [row["id"] for row in rows] == ["full", "partial", "miss", "undisclosed"]
    assert [row["fraction"] for row in rows[:3]] == pytest.approx([1, .3, 0], abs=1e-5)
    assert rows[3]["fraction"] is None
    assert [row["id"] for row in search((0, 0, 10, 1), "hydrography", table=table)] == ["other_type"]


def test_changed_source_rebuilds_index(tmp_path):
    root, cache = tmp_path / "rows", tmp_path / "cache"
    path = _record(root, "changing", _box(0, 3))
    first = index(root=root, cache_dir=cache)
    assert search((0, 0, 10, 1), "terrain", table=first)[0]["fraction"] == pytest.approx(.3, abs=1e-5)
    _record(root, "changing", _box(0, 10))
    second = index(root=root, cache_dir=cache)
    assert first != second
    assert path.exists()
    assert search((0, 0, 10, 1), "terrain", table=second)[0]["fraction"] == pytest.approx(1)


def test_index_uses_declaration_loader(monkeypatch, tmp_path):
    from trid3nt.sources import catalog
    calls = []
    monkeypatch.setattr(catalog, "declared_specs", lambda: calls.append(True) or {})
    catalog.index(cache_dir=tmp_path)
    assert calls == [True]


def test_spatial_install_failure_is_typed(monkeypatch):
    import duckdb
    from trid3nt.sources import catalog
    from trid3nt.errors import DeclarativeError
    class Connection:
        def execute(self, statement):
            raise duckdb.Error("unavailable")
        def close(self):
            pass
    monkeypatch.setattr(catalog.duckdb, "connect", lambda: Connection())
    with pytest.raises(DeclarativeError) as caught:
        catalog._connection()
    assert caught.value.error_code == "DUCKDB_SPATIAL_UNAVAILABLE"


def test_default_index_rebuilds_when_loaded_record_changes(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from trid3nt.sources import catalog
    from trid3nt_contracts.coverage import Coverage, CoverageExtent, CoverageWindow
    def spec(east):
        row = Coverage(data_class="terrain", kind="measured", extent=CoverageExtent(
            kind="surface", rings=[[(0, 0), (east, 0), (east, 1), (0, 1)]]),
            window=CoverageWindow(series=False))
        return SimpleNamespace(output=SimpleNamespace(layer_type="raster", style={}), coverage=[row])
    loaded = {"source": spec(3)}
    monkeypatch.setattr(catalog, "declared_specs", lambda: loaded)
    first = catalog.index(cache_dir=tmp_path)
    loaded["source"] = spec(10)
    second = catalog.index(cache_dir=tmp_path)
    assert first != second
    assert catalog.search((0, 0, 10, 1), "terrain", table=second)[0]["fraction"] == pytest.approx(1)
