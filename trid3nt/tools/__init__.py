"""The atomic-tool registry: ``@register_tool`` collects decorated functions into ``TOOL_REGISTRY``, keyed by
``metadata.name``. Every tool is declared by name when this package loads - the rows in ``.rows`` and the source
rows on the sources tree - and its implementation imports when the tool is first read, so a registration-time
``ValidationError`` or ``ToolRegistrationError`` surfaces there; ``load_all`` reads every one at once."""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterator, MutableMapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from trid3nt_contracts.tool_registry import AtomicToolMetadata

__all__ = [
    "RegisteredTool",
    "ToolRegistrationError",
    "TOOL_REGISTRY",
    "ToolRegistry",
    "MOUNTED_TOOLS",
    "mount_tool",
    "mounted_tool_names",
    "unmount_tool",
    "register_tool",
    "get_registered_tools",
    "clear_registry_for_tests",
]


class ToolRegistrationError(RuntimeError):
    """Raised when a tool fails registration (duplicate name, bad metadata)."""


@dataclass(frozen=True)
class RegisteredTool:
    """One entry in ``TOOL_REGISTRY``. ``fn`` is the ORIGINAL undecorated callable -
    the registry deliberately never wraps it - and ``module`` is its ``__module__``
    at registration time."""

    metadata: AtomicToolMetadata
    fn: Callable[..., Any]
    module: str


class ToolRegistry(MutableMapping[str, RegisteredTool]):
    """The one registry: a name is known once declared, and its entry exists once its module has registered it.

    Membership, iteration and ``len`` answer from the declared names without importing; reading an entry imports
    that tool's module; ``values()``, ``items()`` and ``dict(...)`` read every entry. Iteration order is the
    order the names were declared, then registered."""

    def __init__(self) -> None:
        self._entries: dict[str, RegisteredTool] = {}
        self._loaders: dict[str, Callable[[], None]] = {}
        self._names: dict[str, None] = {}

    def declare(self, name: str, loader: Callable[[], None]) -> None:
        """Name a tool whose ``loader`` registers it on first read; a name already registered keeps its entry."""
        if name not in self._entries:
            self._loaders[name] = loader
        self._names.setdefault(name)

    def peek(self, name: str) -> RegisteredTool | None:
        """The entry if its module has registered it, without importing anything."""
        return self._entries.get(name)

    def load_all(self) -> int:
        """Read every declared tool, so a registration error anywhere surfaces now -> the registry's size."""
        for name in list(self._names):
            self[name]
        return len(self._names)

    def __getitem__(self, name: str) -> RegisteredTool:
        entry = self._entries.get(name)
        if entry is not None:
            return entry
        loader = self._loaders.get(name)
        if loader is None:
            raise KeyError(name)
        loader()
        entry = self._entries.get(name)
        if entry is None:
            raise ToolRegistrationError(f"tool {name!r} is declared, but loading it registered no tool of that name.")
        return entry

    def __setitem__(self, name: str, entry: RegisteredTool) -> None:
        self._entries[name] = entry
        self._loaders.pop(name, None)
        self._names.setdefault(name)

    def __delitem__(self, name: str) -> None:
        if name not in self._names:
            raise KeyError(name)
        self._entries.pop(name, None)
        self._loaders.pop(name, None)
        del self._names[name]

    def __contains__(self, name: object) -> bool:
        return name in self._names

    def __iter__(self) -> Iterator[str]:
        return iter(list(self._names))

    def __len__(self) -> int:
        return len(self._names)

    def clear(self) -> None:
        self._entries.clear()
        self._loaders.clear()
        self._names.clear()


#: Keyed by ``metadata.name``; a decorated tool registers when its module imports.
TOOL_REGISTRY = ToolRegistry()


# An atomic tool is a fetcher or an irreducible primitive. An ANALYSIS (tools composed, a threshold applied)
# is code run in the box, not a registration: it freezes one question's answer into the surface and
# every extra tool is a name retrieval must rank.
def register_tool(
    metadata: AtomicToolMetadata,
    *,
    supports_global_query: bool | None = None,
    payload_mb_estimator_name: str | None = None,
    read_only_hint: bool | None = None,
    open_world_hint: bool | None = None,
    destructive_hint: bool | None = None,
    idempotent_hint: bool | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """A decorator recording ``fn`` + ``metadata`` in ``TOOL_REGISTRY`` and giving
    back ``fn`` UNCHANGED. A kwarg left ``None`` keeps what the metadata declares;
    a duplicate name raises ``ToolRegistrationError`` at IMPORT time."""
    if not isinstance(metadata, AtomicToolMetadata):
        raise TypeError(
            f"register_tool expects AtomicToolMetadata, got {type(metadata).__name__}"
        )

    # ``model_copy`` re-runs the validators (``validate_assignment``), so a bad combination fails at import.
    overrides: dict[str, Any] = {}
    if supports_global_query is not None:
        overrides["supports_global_query"] = supports_global_query
    if payload_mb_estimator_name is not None:
        overrides["payload_mb_estimator_name"] = payload_mb_estimator_name
    if read_only_hint is not None:
        overrides["read_only_hint"] = read_only_hint
    if open_world_hint is not None:
        overrides["open_world_hint"] = open_world_hint
    if destructive_hint is not None:
        overrides["destructive_hint"] = destructive_hint
    if idempotent_hint is not None:
        overrides["idempotent_hint"] = idempotent_hint
    if overrides:
        metadata = metadata.model_copy(update=overrides)

    def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        name = metadata.name
        existing = TOOL_REGISTRY.peek(name)
        if existing is not None:
            raise ToolRegistrationError(
                f"tool {name!r} is already registered "
                f"(existing from module {existing.module!r}, "
                f"new from module {fn.__module__!r}); duplicate registrations "
                f"are rejected at import time per FR-CE-8."
            )
        TOOL_REGISTRY[name] = RegisteredTool(
            metadata=metadata, fn=fn, module=fn.__module__
        )
        return fn

    return _decorator


#: Tools a live session MOUNTED rather than an import registering. Visibility floors carry them by name:
#: the retrieval index predates them and can never rank one.
MOUNTED_TOOLS: set[str] = set()


def mount_tool(metadata: AtomicToolMetadata,
               fn: Callable[..., Any]) -> str:
    """Add one session-scoped tool to the registry -> its name. A name already
    registered, mounted or imported, is REFUSED rather than replaced: the caller
    would be shadowing a tool it does not own."""
    name = metadata.name
    existing = TOOL_REGISTRY.get(name)
    if existing is not None:
        raise ToolRegistrationError(
            f"tool {name!r} is already registered (from module "
            f"{existing.module!r}); a mounted tool cannot shadow it.")
    TOOL_REGISTRY[name] = RegisteredTool(
        metadata=metadata, fn=fn, module=getattr(fn, "__module__", "<mounted>"))
    MOUNTED_TOOLS.add(name)
    return name


def unmount_tool(name: str) -> None:
    """Remove a MOUNTED tool. An imported tool is never removed by this seam."""
    if name not in MOUNTED_TOOLS:
        return
    MOUNTED_TOOLS.discard(name)
    TOOL_REGISTRY.pop(name, None)


def mounted_tool_names() -> frozenset[str]:
    """The currently mounted tool names, as a visibility floor."""
    return frozenset(MOUNTED_TOOLS)


def get_registered_tools() -> list[RegisteredTool]:
    """A snapshot of the registry sorted by ``metadata.name``, so the declaration
    order is deterministic across runs."""
    return sorted(TOOL_REGISTRY.values(), key=lambda t: t.metadata.name)


def clear_registry_for_tests() -> None:
    """Empty the registry. ONLY for tests; never call from product code."""
    TOOL_REGISTRY.clear()
    MOUNTED_TOOLS.clear()


def _declare_all() -> None:
    from ..sources.declared import source_rows
    from .rows import HEAD, SCRIPT_TEMPLATES, TAIL

    for name, module in HEAD:
        TOOL_REGISTRY.declare(name, partial(importlib.import_module, module))
    for name in source_rows():
        TOOL_REGISTRY.declare(name, partial(_load_source, name))
    for name, module in TAIL:
        loader = partial(_load_template_script, name) if name in SCRIPT_TEMPLATES else partial(importlib.import_module, module)
        TOOL_REGISTRY.declare(name, loader)


def _load_template_script(name: str) -> None:
    from ..templates import register_script

    register_script(name)


def _load_source(name: str) -> None:
    from ..sources._router.registration import register_source

    register_source(name)


_declare_all()
