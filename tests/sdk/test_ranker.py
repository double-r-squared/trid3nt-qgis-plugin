"""The ranker orders what the connections reveal and adds or removes nothing."""

import time

from trid3nt.assist.connections import Need, candidates, rank
from trid3nt.assist.inventory import Node
from trid3nt.assist.ports import Port
from trid3nt.assist.ranker import same_rank

ELEVATION = Port("raster", None, frozenset({"elevation"}))


def _node(name, *meaning, form="raster", needs=None, help="", available=True, passes=False):
    return Node(name, "routine", (needs,) if needs else (), (Port(form, None, frozenset(meaning)),), help,
                passes=passes, available=available)


def _ids(chains):
    return [[step.id for step in chain] for chain in chains]


def test_rank_returns_the_chains_it_was_given_none_added_none_removed():
    need = Need(ELEVATION)
    found = candidates(need)
    ranked = rank(need, found)
    assert len(ranked) == len(found) and {id(chain) for chain in ranked} == {id(chain) for chain in found}
    assert rank(need, []) == [] and rank(need, found + found[:1]).count(found[0]) == 2


def test_a_need_that_states_no_meaning_is_ranked_fast_over_tens_of_thousands_of_chains():
    need = Need(Port())
    found = candidates(need)
    assert len(found) > 10_000
    started = time.perf_counter()
    ranked = rank(need, found)
    assert time.perf_counter() - started < 5 and len(ranked) == len(found)


def test_an_available_chain_ranks_before_an_unavailable_one_whatever_else_they_state():
    gone = (_node("gone", "elevation", available=False),)
    here = (_node("here", "elevation", help="a plain helper"),)
    assert _ids(rank(Need(ELEVATION), [gone, here])) == [["here"], ["gone"]]


def test_the_wanted_meaning_ranks_before_a_child_of_it():
    child, exact = (_node("child", "terrain"),), (_node("exact", "elevation"),)
    assert _ids(rank(Need(ELEVATION), [child, exact])) == [["exact"], ["child"]]
    assert _ids(rank(Need(ELEVATION), [exact, child])) == [["exact"], ["child"]]


def test_a_shorter_chain_ranks_before_a_longer_one_of_the_same_meaning():
    start = _node("start", "terrain")
    step = _node("step", "elevation", needs=Port("raster"), passes=False)
    direct = (_node("direct", "elevation"),)
    assert _ids(rank(Need(ELEVATION), [(start, step), direct])) == [["direct"], ["start", "step"]]


def test_the_meaning_outranks_the_length():
    long_exact = (_node("a", "terrain"), _node("b", "elevation", needs=Port("raster")))
    short_child = (_node("c", "terrain"),)
    assert _ids(rank(Need(ELEVATION), [short_child, long_exact]))[0] == ["a", "b"]


def test_the_help_text_that_states_the_needs_words_breaks_what_the_rest_leaves_equal():
    bare = (_node("bare", "elevation", help="Does something to a layer."),)
    stated = (_node("stated", "elevation", help="Gives an elevation raster for a place."),)
    assert _ids(rank(Need(ELEVATION), [bare, stated], words=["raster"])) == [["stated"], ["bare"]]
    assert _ids(rank(Need(ELEVATION), [bare, stated])) == [["bare"], ["stated"]]


def test_a_full_tie_keeps_the_order_it_came_in():
    one, two = (_node("one", "elevation"),), (_node("two", "elevation"),)
    assert _ids(rank(Need(ELEVATION), [two, one])) == [["two"], ["one"]]
    assert same_rank(Need(ELEVATION), one, two)


def test_a_source_ranks_by_the_facts_its_record_states_read_against_the_run():
    from trid3nt.runtime.match import Need as Run

    need = Need(Port("raster", None, frozenset({"terrain"})))
    found = candidates(need)[::-1]
    run = Run(slot="ground", data_class="terrain", mesh_m=20.0)
    ranked = _ids(rank(need, found, run=run))
    fine = {chain[0].id: min(row["resolution_m"] or 1e9 for row in chain[0].facts["coverage"]) for chain in found}
    resolving = [name for (name,) in ranked if fine[name] <= 20.0]
    assert {name for (name,) in ranked[: len(resolving)]} == set(resolving) and 0 < len(resolving) < len(ranked)


def test_a_slot_ranks_the_same_through_the_fill_and_through_the_connections():
    from trid3nt.runtime.match import Need as Run, ranked_choice

    for data_class, meaning in (("terrain", "terrain"), ("hydrography", "hydrography")):
        run = Run(slot="ground", data_class=data_class, mesh_m=30.0)
        _, filled = ranked_choice(run)
        need = Need(Port(meaning=frozenset({meaning})))
        revealed = [chain[0].id for chain in rank(need, candidates(need), run=run) if len(chain) == 1
                    and chain[0].library == "source"]
        assert [name for name in revealed if name in filled] == [name for name in filled if name in revealed]


def test_the_operations_that_take_a_link_are_listed_in_rank_order_and_an_unavailable_one_comes_last():
    from trid3nt import find
    from trid3nt.assist.connections import after, link_port
    from trid3nt.assist.inventory import node

    link = find("terrain").fetch("usgs.three_dep.one_3_arcsec")
    listed = [row["name"] for row in after(link)["operations"]]
    need = Need(None, link_port(link))
    ranked = [chain[0].id for chain in rank(need, [chain for chain in candidates(need) if len(chain) == 1])]
    assert listed == ranked
    steps = [node(name) for name in listed]
    open_first = [step.available for step in steps]
    assert not all(open_first) and open_first == sorted(open_first, reverse=True)
