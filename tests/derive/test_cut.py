"""``cut``: area removed from a domain layer, offline.

It declares the kinds it reads and gives, is excluded for a kind it cannot read, refuses a line as the area, and runs as a link
of a chain that replays from the lock with its fetch pinned; the domain made from its result is the water less every cut."""

from __future__ import annotations

import asyncio
import json

import pytest

from trid3nt import case, find
from trid3nt.assist import retrieval
from trid3nt.assist.connections import Need, candidates, link_port
from trid3nt.assist.ports import Port
from trid3nt.assist.search import search
from trid3nt.entries import CATALOGS
from trid3nt.inputs.domain import domain
from trid3nt.routines import OpsError
from trid3nt.routines.cut import cut

_WATER = {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]}
_PIER = {"type": "Polygon", "coordinates": [[[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]]}
_MOLE = {"type": "Polygon", "coordinates": [[[8, -1], [9, -1], [9, 3], [8, 3], [8, -1]]]}
_LINE = {"type": "LineString", "coordinates": [[4, 4], [6, 6]]}


def _layer(geometry):
    return {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": geometry}]}


def test_the_catalog_carries_cut_and_ranks_it_within_the_routines(monkeypatch):
    monkeypatch.setattr(retrieval, "_try_sentence_transformers_backend", lambda: None)
    index = retrieval._get_entry_index("routine")
    assert "cut" in CATALOGS["routine"]
    phrases = index.synthetic_queries[index.tool_names.index("cut")]
    assert phrases
    assert any("cut" in {row["name"] for row in search("algorithms", phrase, limit=8)} for phrase in phrases)


def _after(have, want=None):
    return {chain[0].id for chain in candidates(Need(want, have)) if len(chain) == 1}


def test_cut_takes_any_vector_and_gives_the_vector_it_was_handed_and_excludes_a_raster():
    line, polygon, raster = Port("vector", "polyline"), Port("vector", "polygon"), Port("raster")
    assert "cut" in _after(line) and "cut" in _after(polygon) and "cut" not in _after(raster)
    assert "cut" in _after(line, Port("vector")) and "cut" not in _after(line, Port("raster"))


def test_each_area_cut_is_recorded_on_the_domain_and_removed_from_the_water():
    from shapely.geometry import shape

    result = cut(cut(_layer(_WATER), _layer(_PIER)), _layer(_MOLE))
    value = domain({**_layer(_WATER), "cut": result.attrs["cut"]})
    assert len(value.cuts) == 2
    assert shape(value.geometry).area == pytest.approx(100.0 - 4.0 - 3.0)
    assert value.cut_features is not None and len(value.cut_features["features"]) == 2


def test_a_domain_with_no_cut_has_none_to_read():
    assert domain(_WATER).cuts == () and domain(_WATER).cut_features is None


def test_a_line_is_no_area_and_refuses_by_name():
    with pytest.raises(OpsError) as refused:
        cut(_layer(_WATER), _layer(_LINE))
    assert refused.value.error_code == "CUT_AREA"


def test_the_cut_runs_as_a_link_that_replays_from_the_pinned_fetch(monkeypatch, tmp_path):
    from trid3nt.inputs.input import Input
    from trid3nt.inputs.slots import DOMAIN
    from trid3nt.runtime import fill
    from trid3nt.runtime.chains import Chains

    source = tmp_path / "water.geojson"
    source.write_text(json.dumps(_layer(_WATER)))
    layer = {"uri": str(source), "name": "water", "layer_type": "vector"}
    c = case(tmp_path / "case")
    root = find("hydrography").fetch("openstreetmap.features", feature="coastline").pipe(cut, _layer(_PIER))
    row = Input(DOMAIN, name="domain").find("hydrography")
    env = fill._Env(run={}, data={})

    async def context(*args):
        return {}

    async def request(env, head, pinned, options, old, **kwargs):
        return {"source": pinned, "request": {}, "source_version": "test", "rank": 1, "count": 1}

    async def fetched(*args):
        return layer

    for name, fn in (("_chain_context", context), ("_chain_request", request), ("_chain_fetch", fetched)):
        monkeypatch.setattr(fill, name, fn)
    monkeypatch.setattr(fill, "_chain_feedback", lambda *args: None)
    first_scratch = c.root / "cache" / "first"
    first_scratch.mkdir(parents=True)
    with c.bound():
        graph = Chains(c.lock, "model", {"domain": root}, {}, first_scratch)
        first = asyncio.run(graph.resolve(env, row, root))
        record = graph.record()
        with graph.values.publish(graph.rows, {}):
            c.lock.data["chains"] = {"version": 1, "models": {"model": record}}
            c.lock.save()
    assert "pipe" in {r["kind"] for r in record["links"].values()}
    assert len(domain(first).cuts) == 1

    async def never(*args):
        raise AssertionError("a pinned source was fetched again")

    monkeypatch.setattr(fill, "_chain_fetch", never)
    second_scratch = c.root / "cache" / "second"
    second_scratch.mkdir()
    with c.bound():
        second = asyncio.run(Chains(c.lock, "model", {"domain": root}, {}, second_scratch).resolve(env, row, root))
    assert domain(second).cuts == domain(first).cuts
