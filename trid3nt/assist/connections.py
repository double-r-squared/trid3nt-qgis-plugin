"""The connections: an edge wherever one node's output port satisfies another node's input port.

Nothing here is written down. Walking the edges reveals chains (soundings, a grid, a datum). A missing fact hides an
edge and never makes one. The ranker (``rank``) orders what ``candidates`` reveals and adds or removes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .inventory import Node
from .ports import Port

__all__ = ["Chain", "Need", "candidates", "rank"]

#: Nodes in the order they run: the first needs no input beyond ``Need.have``, the last gives what the need wants.
#: One node is a chain of one.
Chain = tuple[Node, ...]


@dataclass(frozen=True)
class Need:
    """What a slot asks of the inventory. ``want`` is the port the result must satisfy; ``have`` is the port of a
    value already in hand (the upstream of a pipe), or ``None`` when the chain must begin at a node needing no input."""

    want: Port
    have: Port | None = None


def candidates(need: Need) -> list[Chain]:
    """Every node and chain the connections reveal for ``need``, unordered."""
    return []


def rank(need: Need, found: Sequence[Chain]) -> list[Chain]:
    """Order ``found`` for ``need``, best first. The ranker's only entry: it returns the same chains, never more or fewer."""
    return list(found)
