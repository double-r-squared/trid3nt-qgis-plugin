"""Catalog searches rank declared coverage without excluding misses."""

import pytest
import yaml

from trid3nt.sources.catalog import index, search


def _record(root, name, rings, data_class="terrain", geometry="polygon"):
    path = root / name / "source.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({
        "name": name,
        "output": {"layer_type": "vector", "style": {"geometry": geometry}},
        "coverage": [{"data_class": data_class, "extent": {"rings": rings}}],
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
    _record(root, "other_type", _box(0, 10), "water")
    _record(root, "other_geometry", _box(0, 10), geometry="line")
    table = index(root=root, cache_dir=cache)
    rows = search((0, 0, 10, 1), "terrain", "polygon", table=table)
    assert [row["id"] for row in rows] == ["full", "partial", "miss", "undisclosed"]
    assert [row["fraction"] for row in rows[:3]] == pytest.approx([1, .3, 0], abs=1e-5)
    assert rows[3]["fraction"] is None
    assert [row["id"] for row in search((0, 0, 10, 1), "water", table=table)] == ["other_type"]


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
