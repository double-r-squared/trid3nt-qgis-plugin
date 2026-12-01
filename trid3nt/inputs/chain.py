"""Declarations for data links shared by one or more model inputs."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping

from trid3nt.errors import DeclarationError

if TYPE_CHECKING:
    from .input import Find, Input


@dataclass(frozen=True, eq=False)
class Link:
    """A deferred data result. Assign the same link to share its computation."""

    kind: str
    parent: Find | Link
    action: str | Callable[..., Any] = ""
    args: Mapping[str, Any] = field(default_factory=dict)
    to: str | Path | None = None
    libraries: tuple[str, ...] = ()

    @property
    def head(self) -> Find:
        return self.parent.head if isinstance(self.parent, Link) else self.parent

    def terminal(self, row: Input) -> Find:
        """Return the slot declaration that consumes the chain's result."""
        head = self.head
        if self.kind == "fetch":
            return head
        options = {"data_class": row.data_class, "at": head.options.get("at")}
        if row.slot is not None and row.slot.record:
            options.update({key: head.options[key] for key in ("when", "every", "measured") if key in head.options})
        return replace(head, options=options)

    def search(self, row: Input) -> Input:
        """Describe the source's class before a transformation changes its kind."""
        head = replace(self.head, coverage=())
        data_class = head.options.get("data_class", "")
        if row.slot is not None and data_class in row.slot.classes:
            return head.bind(row)
        search = replace(row, slot=None, data_class=data_class, producer=None, observes="",
                         kind="", span_km=None, geometry=None, coverage_steps=(), default=None)
        return head.bind(search)

    def steps(self, *choices: Any) -> Link:
        return replace(self, parent=self.parent.steps(*choices))

    def optional_find(self, instead_of: str = "") -> Link:
        return replace(self, parent=self.parent.optional_find(instead_of))

    def fetch(self, source: str = "", /, *, to: str | Path | None = None, **request: Any) -> Link:
        """Choose a source for this search. An empty source reuses the pin or ranks a new choice."""
        if self.kind != "find":
            raise DeclarationError("Attach a fetch to its find.", error_code="CHAIN_FETCH_POSITION")
        return Link("fetch", self, source, request, to)

    def derive(self, fn: Callable[..., Any], *, to: str | Path | None = None,
               libraries: tuple[str, ...] = (), **kwargs: Any) -> Link:
        """Run a routine with its native inputs and explicit keyword dependencies."""
        if not getattr(fn, "__module__", "").startswith("trid3nt.routines."):
            raise DeclarationError("A derive link takes a TRID3NT routine.", error_code="CHAIN_DERIVE_REQUIRED")
        return Link("derive", self, fn, kwargs, to, tuple(libraries))

    def pipe(self, fn: Callable[..., Any], *, to: str | Path | None = None,
             libraries: tuple[str, ...] = (), **kwargs: Any) -> Link:
        """Pass an isolated value to a callable. Declare any library versions it depends on."""
        if not callable(fn):
            raise DeclarationError("A pipe link takes a callable.", error_code="CHAIN_CALLABLE_REQUIRED")
        return Link("pipe", self, fn, kwargs, to, tuple(libraries))
