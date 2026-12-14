"""The plan's checklist: one row per data slot, per case-scope link, per ``...`` and per input the fill refused.

A row is resolved (its source and pin), needs a pick (the ranked list), needs a value (``...`` at its case.py line, or
an input nothing stated), is refused (its typed code and sentence) or is blocked (it stands on an open row, named).
The checklist rides on the plan's ``Form``, whose text shows every row.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Sequence

from trid3nt.runtime.fill import ACCEPTED, DEFAULTED, MISSING, REJECTED, _UNSTATED, _WAITS, Verdict

__all__ = ["BLOCKED", "PICK", "REFUSED", "RESOLVED", "Row", "VALUE", "build", "lines", "of_error", "of_verdict", "pinned"]

RESOLVED, PICK, VALUE, REFUSED, BLOCKED = "resolved", "needs pick", "needs value", "refused", "blocked"

#: The refusals that ask for a choice from a ranked list rather than state a failure.
_PICKS = frozenset({_UNSTATED, "CASE_CHOICE_RANK"})


@dataclass(frozen=True)
class Row:
    name: str
    state: str
    detail: str = ""
    code: str = ""

    @property
    def open(self) -> bool:
        return self.state != RESOLVED

    def __str__(self) -> str:
        return f"{self.name}: {self.state}" + (f" {self.code}" if self.code else "") + (f" {self.detail}" if self.detail else "")


def of_error(name: str, code: str, reason: str, *, ranked: Sequence[str] = (), blocked_on: Sequence[str] = (),
             missing: bool = False) -> Row:
    """The row of an input a refusal or a missing value leaves open, by the code that says which."""
    if code == _WAITS:
        return Row(name, BLOCKED, f"on {', '.join(blocked_on)}" if blocked_on else reason, code)
    if code in _PICKS:
        return Row(name, PICK, ", ".join(f"{rank}. {entry}" for rank, entry in enumerate(ranked, 1)) or reason, code)
    return Row(name, VALUE if missing or code == "CASE_VALUE_REQUIRED" else REFUSED, reason, code)


def of_verdict(name: str, verdict: Verdict) -> Row:
    """The row of an input the fill refused or left without a value."""
    return of_error(name, verdict.code, verdict.reason, ranked=verdict.remedies, blocked_on=verdict.blocked_on,
                    missing=verdict.state == MISSING)


def pinned(graph: Mapping[str, Any], name: str) -> str:
    """The source a slot's link fetched and the digest the lock pins its result under, empty where it holds none."""
    links = graph.get("links", {})
    address = graph.get("slots", {}).get(name)
    if (row := links.get(address)) is None:
        return ""
    pin = row["output"][:12]
    while row["kind"] != "fetch" and row["upstream"] and (above := links.get(row["upstream"][0])) is not None:
        row = above
    return f"{row['source']} pin {pin}" if row["kind"] == "fetch" else f"pin {pin}"


def build(first: Sequence[Row], slots: Iterable[str], verdicts: Mapping[str, Verdict],
          graph: Mapping[str, Any]) -> tuple[Row, ...]:
    """``first`` (the rows found before the fill, one per name), then each slot, then every other input the fill
    left open."""
    held: dict[str, Row] = {}
    for row in first:
        before = held.get(row.name)
        held[row.name] = row if before is None else replace(
            before, detail=before.detail if row.detail in before.detail else f"{before.detail} {row.detail}")
    rows, named = list(held.values()), set(held)
    for name in slots:
        if name in named:
            continue
        verdict = verdicts.get(name)
        if verdict is not None and verdict.state not in (ACCEPTED, DEFAULTED):
            rows.append(of_verdict(name, verdict))
        else:
            rows.append(Row(name, RESOLVED, pinned(graph, name) or (verdict.source if verdict else "")))
        named.add(name)
    rows.extend(of_verdict(name, verdict) for name, verdict in verdicts.items()
                if name not in named and verdict.state in (REJECTED, MISSING))
    return tuple(rows)


def lines(rows: Sequence[Row]) -> list[str]:
    """The checklist as plan text: a count line, then one line per row."""
    if not rows:
        return []
    held = sum(row.open for row in rows)
    return [f"  checklist: {f'{held} of {len(rows)} open' if held else 'all resolved'}",
            *(f"    {row}" for row in rows)]
