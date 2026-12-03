"""Report bed coverage and scope a repair to the observed graph output."""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Mapping, NoReturn

from trid3nt.errors import DeclarationError

ACCEPT = "accept"
INTERPOLATE = "interpolate_surface"
MERGE = "merge_surfaces"
WET_HOLE = "BED_WET_HOLE"
GRID_REQUIRED = "BED_SOUNDINGS_GRID_REQUIRED"


def coverage_migration_required() -> NoReturn:
    """Require an explicit migration before an unverified historical plan runs."""
    raise DeclarationError(
        "This declaration uses coverage steps. Keep its pinned inputs and use explicit coverage links in a new case.",
        error_code="COVERAGE_MIGRATION_REQUIRED")


@dataclass(frozen=True)
class CoverageScope:
    """The graph output and wet cut on which a shortfall was observed."""

    slot: str
    address: str
    output: str
    revision: str
    region: Mapping[str, Any]
    frame: str | None
    offset: Any = None


@dataclass(frozen=True)
class CoverageRepair:
    """One operation offered for an observed shortfall."""

    operation: str
    summary: str
    source: str | None = None
    gaps: tuple[str, ...] = ()
    settings: tuple[tuple[str, str, Any], ...] = ()


def acknowledge_coverage(value: Any, *, code: str, revision: str) -> Any:
    """Pass a surface through with an acknowledgement of one observed shortfall.

    The bed slot checks the code and revision against the coverage it observes.
    """
    return value


@dataclass(frozen=True)
class Shortfall:
    """Measured gaps within the wet cut and the operations offered there."""

    code: str
    input: str
    cells: int
    share: float
    farthest_px: int
    accepted: bool = False
    scope: CoverageScope | None = None
    repairs: tuple[CoverageRepair, ...] = ()


@dataclass(frozen=True)
class Coverage:
    """Observed shares, including previously interpolated cells."""

    input: str
    text: tuple[str, ...] = ()
    shares: tuple[tuple[str, float], ...] = ()
    unmeasured: float = 0.0
    shortfall: Shortfall | None = None


#: Whether an unresolved shortfall refuses where nothing binds it: off in the SDK; a host registers its own.
_REGISTERED = {"strict": False}
_STRICT: contextvars.ContextVar[bool | None] = contextvars.ContextVar("trid3nt_strict", default=None)


def register_strict(on: bool) -> None:
    """Install whether an unresolved shortfall refuses where no caller binds it; a later one replaces it."""
    _REGISTERED["strict"] = bool(on)


@contextmanager
def strictness(on: bool) -> Iterator[None]:
    """Hold this task to ``on``: an unresolved shortfall refuses where it is True, warns where it is False."""
    token = _STRICT.set(bool(on))
    try:
        yield
    finally:
        _STRICT.reset(token)


def is_strict() -> bool:
    """The strictness in force: the task's own, else the registered one."""
    bound = _STRICT.get()
    return _REGISTERED["strict"] if bound is None else bound


def refuses(shortfall: Shortfall) -> bool:
    """Does this shortfall refuse: unaccepted, under strict."""
    return not shortfall.accepted and is_strict()


#: What each input's ingestion reported of its coverage in the fill in progress, the last report by input.
_REPORTS: contextvars.ContextVar[dict[str, Coverage] | None] = contextvars.ContextVar(
    "trid3nt_coverage_reports", default=None)


def report(coverage: Coverage) -> None:
    """Hold ``coverage`` as its input's on the fill in progress; outside one it is dropped."""
    held = _REPORTS.get()
    if held is not None:
        held[coverage.input] = coverage


def reported(name: str) -> Coverage | None:
    """What the fill in progress holds of one input's coverage."""
    return (_REPORTS.get() or {}).get(name)


def bind_reports() -> contextvars.Token:
    """Open the coverage reports of one fill -> the token that closes them."""
    return _REPORTS.set({})


def drain_reports(token: contextvars.Token) -> dict[str, Coverage]:
    """Close the reports and return them by input."""
    held = dict(_REPORTS.get() or {})
    _REPORTS.reset(token)
    return held
