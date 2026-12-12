"""The ranker: the order of what the connections reveal. It adds and removes nothing and never re-decides compatibility.

One plain sort key, read left to right; a later signal only separates what every earlier one leaves equal:

1. available before unavailable (a chain is available when every node of it is);
2. meaning: how far the meaning the chain gives sits below the meaning the need wants (0 when it is the wanted
   meaning, 1 for a child of it, 2 for a child of that); a need that wants no meaning leaves every chain at 0;
3. shorter chain before longer;
4. a source's stated facts, read against the run the need belongs to (``runtime.match.fact_key``: provenance,
   coverage of the box, station distance, cell against the mesh, recency, frame); a chain that begins at no source
   states none and follows those that do;
5. the library's own help text: how many of the caller's words (what the run asks for in its own terms: the quantity
   or the measured word) and the wanted port's name the help of the chain's nodes states, most first. The meaning
   is not a word here: every candidate was admitted on it, so it separates none of them.

A full tie keeps the order it came in.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Sequence

from .connections import Chain, Need, output_of
from .inventory import Node
from .ports import Port, ancestors

if TYPE_CHECKING:
    from trid3nt.runtime.match import Need as Run

__all__ = ["rank", "same_rank"]

_WORD = re.compile(r"[a-z0-9]+")
#: What a node that states no coverage reads as: after every source that states one.
_NO_FACTS = (float("inf"),) * 7
_FAR = 1_000


class _Order:
    """The key of each chain for one need and run; what a node states is read once per node."""

    def __init__(self, need: Need, run: "Run | None", words: Sequence[str] = ()) -> None:
        self.need, self.run = need, run
        want = need.want
        self.wanted = want.meaning if want is not None else frozenset()
        self.words = frozenset(token for text in (*words, want.name if want is not None else "")
                               for token in _WORD.findall(text.lower()))
        self._facts: dict[int, tuple[float, ...]] = {}
        self._tokens: dict[int, frozenset[str]] = {}

    def key(self, chain: Chain) -> tuple[Any, ...]:
        return (0 if all(step.available for step in chain) else 1, self._distance(chain), len(chain),
                self._stated(chain[0]) if chain[0].library == "source" else _NO_FACTS, -self._help(chain))

    def _distance(self, chain: Chain) -> int:
        if not self.wanted:
            return 0
        given: Port | None = self.need.have
        for step in chain:
            given = output_of(step, given)
        assert given is not None
        if not given.meaning:
            return _FAR
        return max(min((ancestors(stated).index(wanted) for wanted in self.wanted if wanted in ancestors(stated)),
                       default=_FAR) for stated in given.meaning)

    def _stated(self, step: Node) -> tuple[float, ...]:
        held = self._facts.get(id(step))
        if held is None:
            held = self._facts[id(step)] = self._read(step)
        return held

    def _read(self, step: Node) -> tuple[float, ...]:
        from trid3nt.runtime.match import fact_key
        from trid3nt_contracts.coverage import Coverage

        rows = [row if isinstance(row, Coverage) else Coverage.model_validate(row)
                for row in step.facts.get("coverage", ())]
        if self.wanted:
            rows = [row for row in rows if any(wanted in ancestors(row.data_class) for wanted in self.wanted)] or rows
        keys = [fact_key(self.run, row, step.facts.get("fraction")) for row in rows]
        return min(keys, default=_NO_FACTS)

    def _help(self, chain: Chain) -> int:
        if not self.words:
            return 0
        stated: set[str] = set()
        for step in chain:
            held = self._tokens.get(id(step))
            if held is None:
                held = self._tokens[id(step)] = frozenset(_WORD.findall(f"{step.id} {step.help}".lower()))
            stated |= held
        return len(self.words & stated)


def rank(need: Need, found: Sequence[Chain], *, run: "Run | None" = None,
         words: Sequence[str] = ()) -> list[Chain]:
    """``found`` for ``need``, best first: the same chains, none added, none removed. ``run`` is the slot's runtime
    need (place, window, mesh cell, frame), which a source's stated facts are read against; ``words`` are the caller's
    own words for what it asks, which the help text is read against."""
    order = _Order(need, run, words)
    return sorted(found, key=order.key)


def same_rank(need: Need, first: Chain, second: Chain, *, run: "Run | None" = None,
              words: Sequence[str] = ()) -> bool:
    """Whether no signal separates two chains: the ranker's own tie."""
    order = _Order(need, run, words)
    return order.key(first) == order.key(second)
