"""The connections: an edge wherever one node's output port satisfies another node's input port.

Nothing here is written down. Walking the edges reveals chains (soundings, a grid, a datum). A missing fact hides an
edge and never makes one. The ranker (``rank``) orders what ``candidates`` reveals and adds or removes nothing.

A chain is walked backward from the port a need wants: each node that gives it, then each node that gives that node's
primary input, until a node needs no input (a source) or the value in hand satisfies the input. Termination: for each
node that gives the want, only the shortest chains that feed it; no node twice on a chain; a step that leaves the port
type where it was (a clip, a datum move) joins no chain, it is a candidate beside the value it can take; a step whose
input nothing can give is never taken.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Sequence

from .inventory import Node, inventory
from .ports import Form, Port, is_a, satisfies

__all__ = ["Chain", "Need", "after", "candidates", "declared_port", "link_port", "output_of", "rank", "wire"]

#: Nodes in the order they run: the first needs no input beyond ``Need.have``, the last gives what the need wants.
#: One node is a chain of one.
Chain = tuple[Node, ...]


@dataclass(frozen=True)
class Need:
    """What a slot asks of the inventory.

    ``want`` is the port the result must satisfy, or ``None`` for every node the value in hand can feed. ``have`` is
    the port of a value already in hand (the upstream of a pipe), or ``None`` when a chain must begin at a node that
    needs no input."""

    want: Port | None = None
    have: Port | None = None


def output_of(node: Node, given: Port | None = None) -> Port:
    """What ``node`` gives when fed ``given``: a pass-through node states the meaning ``given`` stated."""
    port = node.output
    if node.passes and given is not None:
        return replace(port, meaning=given.meaning)
    return port


def _narrow(wanted: frozenset[str], accepted: frozenset[str]) -> frozenset[str] | None:
    """The meanings an upstream must state so that its value is both ``wanted`` and ``accepted``; ``None`` when none can."""
    if not wanted:
        return accepted
    if not accepted:
        return wanted
    meet = {a for a in accepted for w in wanted if is_a(a, w)} | {w for w in wanted for a in accepted if is_a(w, a)}
    return frozenset(meet) or None


def _producers(want: Port, nodes: Sequence[Node]) -> list[tuple[Node, Port | None]]:
    """Each node that can give ``want`` and the port its primary input must then be fed: ``None`` for a node needing
    no input. A pass-through node gives ``want`` when an input stating what ``want`` requires can reach it."""
    found: list[tuple[Node, Port | None]] = []
    for node in nodes:
        out, primary = node.output, node.primary
        if out.form == "unknown":
            continue
        if node.passes and primary is not None:
            if (want.form not in ("unknown", out.form) or want.geometry not in (None, out.geometry)
                    or (meaning := _narrow(want.meaning, primary.meaning)) is None):
                continue
            found.append((node, replace(primary, meaning=meaning)))
        elif satisfies(out, want):
            found.append((node, primary))
    return found


def _kind(port: Port) -> tuple[Any, ...]:
    return port.form, port.geometry, tuple(sorted(port.meaning))


def candidates(need: Need) -> list[Chain]:
    """Every node and chain the connections reveal for ``need``, unordered.

    For each node that gives what the need wants, the shortest chains that feed it: one node when the value in hand
    (or no input) feeds it, else the chains of the next length, and so on. A step that leaves the port type where it
    was joins no chain, and no node is used twice; a step whose input nothing can give is never taken."""
    nodes = inventory("routine", "source", "qgis", "python")
    have = need.have
    if need.want is None:
        return [] if have is None else [(node,) for node in nodes if node.primary is not None
                                        and satisfies(have, node.primary)]
    held: dict[tuple[Any, ...], list[tuple[Node, Port | None]]] = {}

    def producers(want: Port) -> list[tuple[Node, Port | None]]:
        return held.setdefault(_kind(want), _producers(want, nodes))

    def starts(feed: Port | None) -> bool:
        return feed is None if have is None else feed is not None and satisfies(have, feed)

    reach: set[tuple[Any, ...]] = set()
    pending: dict[tuple[Any, ...], Port] = {}
    stack = [need.want]
    while stack:
        port = stack.pop()
        if _kind(port) in pending:
            continue
        pending[_kind(port)] = port
        stack.extend(feed for _, feed in producers(port) if feed is not None)
    grown = True
    while grown:
        grown = False
        for key, port in pending.items():
            if key not in reach and any(starts(feed) or feed is not None and _kind(feed) in reach
                                        for _, feed in producers(port)):
                reach.add(key)
                grown = True

    found: list[Chain] = []
    for last, feed in producers(need.want):
        if feed is not None and not starts(feed) and (_kind(feed) == _kind(need.want) or _kind(feed) not in reach):
            continue
        level = [((last,), feed, frozenset({_kind(need.want)}))]
        while level and not any(starts(held_feed) for _, held_feed, _ in level):
            level = [((node, *chain), upstream, kinds if upstream is None else kinds | {_kind(upstream)})
                     for chain, wanted, kinds in level if wanted is not None
                     for node, upstream in producers(wanted)
                     if node not in chain and (starts(upstream) if upstream is None else
                                               starts(upstream) or _kind(upstream) not in kinds
                                               and _kind(upstream) in reach)]
        found.extend(chain for chain, wanted, _ in level if starts(wanted))
    return [chain for chain in found if _runs(chain, need)]


def _runs(chain: Chain, need: Need) -> bool:
    """Whether feeding the chain forward gives ``need.want``: the check that the walk back reached a true chain."""
    given = need.have
    for node in chain:
        if node.primary is not None and (given is None or not satisfies(given, node.primary)):
            return False
        given = output_of(node, given)
    return need.want is None or satisfies(given, need.want)


def rank(need: Need, found: Sequence[Chain], *, run: Any = None, words: Sequence[str] = ()) -> list[Chain]:
    """Order ``found`` for ``need``, best first. The ranker's only entry: it returns the same chains, never more or fewer.

    ``run`` is the runtime need of a slot (``runtime.match.Need``) that a source's stated facts are read against;
    ``words`` are the caller's own words for what it asks, which the nodes' help text is read against."""
    from .ranker import rank as ordered

    return ordered(need, found, run=run, words=words)


def link_port(link: Any) -> Port:
    """The port a link gives, read from the nodes along it; unknown wherever a fact is missing."""
    from trid3nt.entries import CATALOGS
    from .inventory import node, python_node, source_port

    if link.kind == "fetch" and isinstance(link.action, str):
        return source_port(link.action, link.head.options.get("data_class", ""))
    if link.kind != "pipe":
        return Port()
    if isinstance(link.action, str):
        step = node(link.action, "qgis")
    else:
        named = next((name for name in CATALOGS["routine"] if CATALOGS["routine"][name].fn is link.action), None)
        step = node(named, "routine") if named is not None else python_node(link.action) \
            if callable(link.action) else None
    upstream = link_port(link.parent)
    if step is None or step.primary is None or not satisfies(upstream, step.primary):
        return Port()
    return output_of(step, upstream)


def after(link: Any, want: Port | None = None) -> dict[str, Any]:
    """What can follow ``link``: its output port and every operation that takes it (and, given ``want``, gives it)."""
    have = link_port(link)
    need = Need(want, have)
    operations = [chain[0] for chain in rank(need, [chain for chain in candidates(need) if len(chain) == 1])]
    return {"output": wire(have),
            "operations": [{"name": step.id, "kind": step.library, "description": step.help,
                            "inputs": [wire(port) for port in step.inputs], "output": wire(output_of(step, have))}
                           for step in operations]}


def wire(port: Port) -> dict[str, Any]:
    return {"form": port.form, "classes": sorted(port.meaning), "geometry": port.geometry}


def declared_port(body: dict) -> Port:
    """A port a caller states as ``{form, classes, geometry}``; a name outside the vocabulary refuses."""
    if not isinstance(body, dict) or body.keys() - {"form", "classes", "geometry"}:
        raise ValueError("Supply port fields form, classes and geometry.")
    form, geometry, classes = body.get("form", "unknown"), body.get("geometry"), body.get("classes", ())
    if form not in Form.__args__:
        raise ValueError("Unknown form.")
    if geometry not in (None, "point", "polyline", "polygon"):
        raise ValueError("Unknown geometry.")
    if not isinstance(classes, (list, tuple)) or any(value not in _vocabulary() for value in classes):
        raise ValueError("Unknown meaning.")
    return Port(form, geometry, frozenset(classes))


def _vocabulary() -> frozenset[str]:
    from trid3nt_contracts.coverage import DATA_CLASSES
    from .ports import PARENT

    stated = {meaning for node in inventory("routine", "qgis", "python") for port in (*node.inputs, *node.outputs)
              for meaning in port.meaning}
    return frozenset({*DATA_CLASSES, *PARENT, *PARENT.values(), *stated})
