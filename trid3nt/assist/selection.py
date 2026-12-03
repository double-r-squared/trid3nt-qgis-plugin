"""One-based choices attached to a script's direct declaration."""

from __future__ import annotations

from dataclasses import dataclass
from contextvars import ContextVar
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from sys import _getframe
from typing import TYPE_CHECKING, Collection, Sequence

from trid3nt.errors import DeclarationError
from trid3nt.inputs.chain import Site, call_site

if TYPE_CHECKING:
    from collections.abc import Callable
    from trid3nt.inputs.chain import Link


@dataclass(frozen=True)
class Candidate:
    name: str
    summary: str


@dataclass(frozen=True)
class Selection:
    rank: int
    site: Site
    revision: str | None = None
    implicit: bool = False

    def choose(self, candidates: Sequence[Candidate]) -> Candidate:
        if type(self.rank) is not int or not 1 <= self.rank <= len(candidates):
            _, line, *span = self.site
            column = span[0] + 1 if span else 1
            choices = ", ".join(f"{rank}. {entry.name}" for rank, entry in enumerate(candidates, 1))
            raise DeclarationError(
                f"case.py:{line}:{column}: select({self.rank!r}) needs a rank from this list: {choices or 'no matches'}.",
                error_code="CASE_CHOICE_RANK",
            )
        return candidates[self.rank - 1]


@dataclass
class ExpandLink(Exception):
    node: Link
    entry: Candidate
    rank: int
    count: int
    gaps: tuple[str, ...] = ()
    settings: tuple[tuple[str, str, object], ...] = ()

    retryable = True


source_snapshot: ContextVar[tuple[Path, bytes] | None] = ContextVar("case_choice_source", default=None)


def select(k: int) -> Selection:
    """State a one-based choice to be resolved when the model runs."""
    return at_site(k, call_site(_getframe(1)))


def at_site(rank: int, site: Site, *, implicit: bool = False) -> Selection:
    path = Path(site[0]).resolve()
    body = None
    held = source_snapshot.get()
    if held is not None and held[0] == path:
        body = held[1]
    elif path.name == "case.py":
        from .source import _bytes

        body = _bytes(path)
    return Selection(rank, site, sha256(body).hexdigest() if body is not None else None, implicit)


_RANK: Callable[[str, str], list[str]] | None = None
_HELD: ContextVar[tuple[str, str, tuple[Candidate, ...]] | None] = ContextVar("case_choice_list", default=None)


@contextmanager
def held_candidates(kind: str, intent: str, offered: Sequence[Candidate]):
    """Resolve the declaration against the exact list presented for approval."""
    token = _HELD.set((kind, intent, tuple(offered)))
    try:
        yield
    finally:
        _HELD.reset(token)


def register_entry_ranker(rank: Callable[[str, str], list[str]]) -> None:
    """Register the catalog ranker a session uses for the same choices."""
    global _RANK
    _RANK = rank


def candidates(kind: str, intent: str) -> list[Candidate]:
    """Read the relevant catalog and return its ordered candidates."""
    import re

    from trid3nt.entries import CATALOGS

    held = _HELD.get()
    if held is not None and held[:2] == (kind, intent):
        return list(held[2])
    catalog = CATALOGS[kind]
    tokens = set(re.findall(r"[a-z0-9]+", intent.lower()))
    if not tokens:
        return []
    descriptions = {name: (getattr(entry.fn, "routing_doc", None) or entry.fn.__doc__ or "").strip()
                    for name, entry in catalog.items()}
    if _RANK is not None:
        names = [name for name in dict.fromkeys(_RANK(kind, intent)) if name in catalog]
    else:
        ranked = []
        for name, description in descriptions.items():
            key = set(re.findall(r"[a-z0-9]+", name.lower()))
            prose = set(re.findall(r"[a-z0-9]+", description.lower()))
            score = 3 * len(tokens & key) + len(tokens & prose)
            if score:
                ranked.append((-score, name))
        names = [name for _, name in sorted(ranked)]
    return [Candidate(name, descriptions[name].split("\n", 1)[0]) for name in names]


def operation_settings(operation: str, stated: Collection[str] = ()) -> tuple[tuple[str, str, object], ...]:
    """Resolve approved operation arguments that the declaration leaves unstated."""
    from trid3nt.settings import setting

    names = (("algorithm", "FILL_ALGORITHM"), ("max_distance", "FILL_MAX_DISTANCE"))
    if operation == "merge_surfaces":
        names = (("buffer_cells", "MERGE_BUFFER_CELLS"), *names)
    elif operation != "interpolate_surface":
        return ()
    return tuple((arg, key, setting(key)) for arg, key in names if arg not in stated)
