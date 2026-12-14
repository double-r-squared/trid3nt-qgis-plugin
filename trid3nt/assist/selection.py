"""One-based choices attached to a script's direct declaration."""

from __future__ import annotations

from dataclasses import dataclass, field
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Collection, Sequence

from trid3nt.errors import DeclarationError
from trid3nt.inputs.chain import Site, call_site

if TYPE_CHECKING:
    from trid3nt.inputs.chain import Link


@dataclass(frozen=True)
class Candidate:
    name: str
    summary: str


@dataclass(frozen=True)
class Choice:
    rank: int
    site: Site | None = field(default=None, metadata={"source_span": True})
    revision: str | None = field(default=None, metadata={"source_span": True})
    name: str = ""

    @property
    def argument(self) -> int | str:
        """What case.py states: the entry's name, else its rank."""
        return self.name or self.rank

    def position(self, candidates: Sequence[Candidate], entry: Candidate) -> int:
        """The one-based rank the chosen entry holds in ``candidates``."""
        return next(rank for rank, held in enumerate(candidates, 1) if held.name == entry.name)

    def choose(self, candidates: Sequence[Candidate]) -> Candidate:
        if self.name:
            held = next((entry for entry in candidates if entry.name == self.name), None)
            if held is None:
                _, line, *span = self.site or ("case.py", 1)
                column = span[0] + 1 if span else 1
                choices = ", ".join(f"{rank}. {entry.name}" for rank, entry in enumerate(candidates, 1))
                raise DeclarationError(
                    f"case.py:{line}:{column}: {self.name!r} is not among these: {choices or 'no matches'}.",
                    error_code="CASE_CHOICE_RANK",
                )
            return held
        if type(self.rank) is not int or not 1 <= self.rank <= len(candidates):
            _, line, *span = self.site or ("case.py", 1)
            column = span[0] + 1 if span else 1
            choices = ", ".join(f"{rank}. {entry.name}" for rank, entry in enumerate(candidates, 1))
            raise DeclarationError(
                f"case.py:{line}:{column}: pick({self.rank!r}) needs a rank from this list: {choices or 'no matches'}.",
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


def at_site(rank: int | str, site: Site) -> Choice:
    path = Path(site[0]).resolve()
    body = None
    held = source_snapshot.get()
    if held is not None and held[0] == path:
        body = held[1]
    elif path.name == "case.py":
        from .source import _bytes

        body = _bytes(path)
    revision = sha256(body).hexdigest() if body is not None else None
    return Choice(0, site, revision, rank) if isinstance(rank, str) else Choice(rank, site, revision)


def candidates(kind: str, intent: str) -> list[Candidate]:
    """Read the relevant catalog and return its ordered candidates."""
    from trid3nt.entries import CATALOGS
    from .retrieval import rank_entries

    if not intent.strip():
        return []
    catalog = CATALOGS[kind]
    descriptions = {name: (getattr(entry.fn, "routing_doc", None) or entry.fn.__doc__ or "").strip()
                    for name, entry in catalog.items()}
    names = [name for name in dict.fromkeys(rank_entries(kind, intent)) if name in catalog]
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
