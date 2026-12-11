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
    from trid3nt.assist.selection import Selection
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
    action: str | Callable[..., Any] | Selection = ""
    args: Mapping[str, Any] = field(default_factory=dict)
    to: str | Path | None = None
    libraries: tuple[str, ...] = ()
    site: Site | None = field(default=None, repr=False, metadata={"source_span": True})
    form: type | None = None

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

    def fetch(self, source: str | Selection = "", /, *, to: str | Path | None = None, **request: Any) -> Link:
        """Choose a source for this search. An empty source reuses the pin or ranks a new choice."""
        if self.kind != "find":
            raise DeclarationError("Attach a fetch to its find.", error_code="CHAIN_FETCH_POSITION")
        frame = sys._getframe(1)
        if frame.f_globals.get("__name__") == "trid3nt.inputs.input":
            frame = frame.f_back
        site = call_site(frame)
        if source == "" and Path(site[0]).name == "case.py":
            from trid3nt.assist.selection import at_site

            source = at_site(1, site, implicit=True)
        return Link("fetch", self, source, request, to, site=site)

    def pipe(self, fn: Callable[..., Any] | Selection, *positional: Any, to: str | Path | None = None,
             libraries: tuple[str, ...] = (), **kwargs: Any) -> Link:
        """Pass an isolated value to a callable. Declare any library versions it depends on."""
        from trid3nt.assist.selection import Selection

        if not callable(fn) and not isinstance(fn, Selection):
            raise DeclarationError("A pipe link takes a callable.", error_code="CHAIN_CALLABLE_REQUIRED")
        if positional:
            from inspect import Parameter, signature

            try:
                bound = signature(fn).bind_partial(None, *positional, **kwargs)
            except (TypeError, ValueError) as exc:
                raise DeclarationError("The pipe arguments do not fit the callable.",
                                       error_code="CHAIN_ARGUMENTS") from exc
            names = list(signature(fn).parameters)[1:1 + len(positional)]
            if (len(names) != len(positional)
                    or any(name not in bound.arguments or signature(fn).parameters[name].kind
                           is not Parameter.POSITIONAL_OR_KEYWORD for name in names)):
                raise DeclarationError("The pipe positional arguments need named parameters.",
                                       error_code="CHAIN_ARGUMENTS")
            kwargs = {**dict(zip(names, positional)), **kwargs}
        frame = sys._getframe(1)
        return Link("pipe", self, fn, kwargs, to, tuple(libraries), call_site(frame))

    def help(self, destination=None):
        """Describe the declared result and operations compatible with it."""
        from trid3nt.assist.entry_help import link_help

        return link_help(self, destination)

    def qgis(self, algorithm: str | Selection, *, to: str | Path | None = None, **params: Any) -> Link:
        """Apply a verified QGIS Processing ID through the live session."""
        from trid3nt.assist.selection import Selection

        if not isinstance(algorithm, (str, Selection)) or self.kind == "find":
            raise DeclarationError("QGIS takes a Processing ID and an input link.", error_code="QGIS_LINK_ARGUMENTS")
        return Link("qgis", self, algorithm, params, to, site=call_site(sys._getframe(1)))
