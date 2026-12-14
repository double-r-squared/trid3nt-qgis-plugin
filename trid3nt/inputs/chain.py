"""Declarations for data links shared by one or more model inputs."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from inspect import getframeinfo
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any, Callable, Mapping

from trid3nt.errors import DeclarationError

if TYPE_CHECKING:
    from types import FrameType
    from trid3nt.assist.selection import Choice
    from .input import Find, Input


Site = tuple[str, int] | tuple[str, int, int, int, int]


@dataclass(frozen=True)
class ModelInput:
    """A model input a link's argument names: the run reads its value where the link runs."""

    name: str


def ref(name: str) -> ModelInput:
    return ModelInput(name)


@dataclass(frozen=True, eq=False)
class DeclarationRegion:
    name: str
    owner: Any = field(repr=False)


def call_site(frame: FrameType) -> Site:
    position = getframeinfo(frame, context=0).positions
    file = frame.f_code.co_filename
    if position.lineno is None or position.col_offset is None \
            or position.end_lineno is None or position.end_col_offset is None:
        return file, frame.f_lineno
    return file, position.lineno, position.col_offset, position.end_lineno, position.end_col_offset


@dataclass(frozen=True, eq=False)
class Link:
    """A deferred data result. Assign the same link to share its computation."""

    kind: str
    parent: Find | Link
    action: str | Callable[..., Any] | Choice = ""
    args: Mapping[str, Any] = field(default_factory=dict)
    to: str | Path | None = None
    libraries: tuple[str, ...] = ()
    site: Site | None = field(default=None, repr=False, metadata={"source_span": True})
    form: type | None = None
    choice_query: str = ""

    @property
    def head(self) -> Find:
        return self.parent.head if isinstance(self.parent, Link) else self.parent

    def terminal(self, row: Input) -> Find:
        """Return the slot declaration that consumes the chain's result."""
        head = self.head
        if self.kind == "fetch":
            return head
        options = {"data_class": row.data_class, "of": row.observes, "at": head.options.get("at"),
                   **({} if row.geometry is None else {"geometry": row.geometry})}
        if row.slot is not None and row.slot.record:
            options.update({key: head.options[key] for key in ("when", "every", "measured") if key in head.options})
        return replace(head, options=options)

    def search(self, row: Input) -> Input:
        """Describe the source's class before a transformation changes its kind."""
        head = self.head
        data_class = head.options.get("data_class", "")
        if row.slot is not None and data_class in row.slot.classes:
            return head.bind(row)
        search = replace(row, slot=None, data_class=data_class, producer=None, observes="",
                         kind="", span_km=None, geometry=None, default=None)
        return head.bind(search)

    def fetch(self, source: str | int = "", /, *, to: str | Path | None = None, **request: Any) -> Link:
        """Choose a source for this search by name or rank."""
        if self.kind != "find":
            raise DeclarationError("Attach a fetch to its find.", error_code="CHAIN_FETCH_POSITION")
        frame = sys._getframe(1)
        while frame.f_globals.get("__name__") in {__name__, "trid3nt.inputs.input"}:
            frame = frame.f_back
        site = call_site(frame)
        if source == "":
            from trid3nt.assist.search import search
            from trid3nt.assist.selection import Candidate, at_site
            from trid3nt_contracts.coverage import DATA_CLASSES
            from trid3nt.entries import CATALOGS

            query = self.head.options.get("data_class", "")
            if not isinstance(query, str):
                raise DeclarationError("State the data class before choosing a source.", error_code="CASE_VALUE_REQUIRED")
            context = {"class": query} if query in DATA_CLASSES else {}
            rows = search("source", query, context=context, limit=max(1, len(CATALOGS["source"])))
            at_site(0, site).choose([Candidate(row["name"], row["what"]) for row in rows])
        if type(source) is int:
            from trid3nt.assist.selection import at_site

            source = at_site(source, site)
        elif not isinstance(source, str):
            raise DeclarationError("Choose a source by name or rank.", error_code="CASE_CHOICE_RANK")
        return Link("fetch", self, source, request, to if to is not None else self.to, site=site)

    def find(self, query: str) -> OperationFind:
        """Search for operations that accept this link."""
        if not isinstance(query, str) or not query.strip():
            raise DeclarationError("State an operation query.", error_code="CASE_CHOICE_QUERY")
        return OperationFind(self, query)

    def pick(self, rank: int | str) -> Link:
        if self.kind == "find":
            return self.fetch(rank)
        raise DeclarationError("Write link.find(query).pick(k) to choose an operation.",
                               error_code="CASE_CHOICE_QUERY")

    def pipe(self, fn: Callable[..., Any] | str, *positional: Any, to: str | Path | None = None,
             libraries: tuple[str, ...] = (), **kwargs: Any) -> Link:
        """Pass a value to a callable or QGIS Processing algorithm."""
        if not callable(fn) and not isinstance(fn, str):
            raise DeclarationError("A pipe takes a callable or Processing id; use link.find(query).pipe(k).",
                                   error_code="CHAIN_CALLABLE_REQUIRED")
        if positional:
            from inspect import Parameter, signature

            try:
                bound = signature(fn).bind_partial(None, *positional, **kwargs)
            except (TypeError, ValueError) as exc:
                raise DeclarationError("The pipe arguments do not fit the callable.", error_code="CHAIN_ARGUMENTS") from exc
            names = list(signature(fn).parameters)[1:1 + len(positional)]
            if (len(names) != len(positional)
                    or any(name not in bound.arguments or signature(fn).parameters[name].kind
                           is not Parameter.POSITIONAL_OR_KEYWORD for name in names)):
                raise DeclarationError("The pipe positional arguments need named parameters.", error_code="CHAIN_ARGUMENTS")
            kwargs = {**dict(zip(names, positional)), **kwargs}
        return Link("pipe", self, fn, kwargs, to, tuple(libraries), call_site(sys._getframe(1)))

    def resolve(self, *, name: str = "") -> Any:
        """Resolve this link without a model -> its value, at the place and window its find states (else the case's
        area), pinned in the lock of the bound case. The same link resolves once; a replay reads the pin. An unbound
        call refuses ``CASE_UNBOUND``: bind a case with ``with case.bound():``."""
        from trid3nt.runtime.scratch import resolve_link

        return resolve_link(self, name)

    def help(self, destination=None):
        """Describe the declared result and the operations that take it, as the connections reveal them."""
        from trid3nt.assist.connections import after, declared_port

        return after(self, declared_port(destination) if isinstance(destination, dict) else destination)


@dataclass(frozen=True)
class OperationFind:
    """An operation question scoped to one upstream link."""

    parent: Link
    query: str

    def pipe(self, rank: int | str, /, *, to: str | Path | None = None, **kwargs: Any) -> Link:
        """Choose an operation of this search by rank or by name."""
        from trid3nt.assist.selection import at_site

        frame = sys._getframe(1)
        while frame.f_globals.get("__name__") == __name__:
            frame = frame.f_back
        site = call_site(frame)
        return Link("pipe", self.parent, at_site(rank, site), kwargs, to, site=site, choice_query=self.query)

    def pick(self, rank: int | str) -> Link:
        return self.pipe(rank)
