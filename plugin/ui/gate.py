"""Gate logic -- PURE PYTHON (no PyQGIS / PyQt imports).

Everything about the dock's gate cards that is NOT a widget, so each gate's
behaviour is unit-testable without QGIS. A gate the server PAUSES a turn on
always has an answer that closes it: unanswerable means a hung turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

__all__ = [
    "GateRequest",
    "SecretRow",
    "answered_line",
    "is_yes_no",
    "parse_gate_request",
    "parse_secrets_list",
    "secrets_list_lines",
]


@dataclass
class GateRequest:
    """Parsed ``gate-request`` payload: the question, the options it is answered by, the warnings shown above it."""

    gate_id: str
    question: str
    options: list
    warnings: list = field(default_factory=list)


def parse_gate_request(payload: dict) -> Optional[GateRequest]:
    """Parse a raw ``gate-request`` payload dict; None when it carries no id to answer against or no option to answer
    with - a gate with no way to close it would hang the turn."""
    if not isinstance(payload, dict):
        return None
    gate_id = payload.get("gate_id")
    options = [str(o) for o in payload.get("options") or [] if isinstance(o, str) and o]
    if not isinstance(gate_id, str) or not gate_id or not options:
        return None
    warnings = [{"text": str(w.get("text") or ""), "hint": w.get("hint") if isinstance(w.get("hint"), str) else None}
                for w in payload.get("warnings") or [] if isinstance(w, dict) and w.get("text")]
    return GateRequest(gate_id=gate_id, question=str(payload.get("question") or ""), options=options,
                       warnings=warnings)


def is_yes_no(request: GateRequest) -> bool:
    """Whether the gate is the yes/no kind: two buttons rather than a list."""
    return request.options == ["yes", "no"]


def answered_line(request: GateRequest, answer: str) -> str:
    """The one line a gate folds to once answered."""
    return f"Answered {answer}." if is_yes_no(request) else f"Chose: {answer}"


# The raw key value NEVER appears here, only ``vault_ref`` records, and a vault_ref is never logged.


@dataclass
class SecretRow:
    """One parsed ``SecretRecord`` (defensive; raw key never present)."""

    secret_id: str
    provider: str
    case_id: Optional[str] = None
    label: Optional[str] = None
    is_active: bool = True

    @property
    def display(self) -> str:
        return self.label or self.provider or self.secret_id


def parse_secrets_list(payload: dict) -> list:
    """Parse a raw ``secrets-list`` payload into ``SecretRow``s (defensive:
    a missing/non-list ``secrets`` field or a row without a usable
    ``secret_id``/``provider`` is skipped, never raised on)."""
    if not isinstance(payload, dict):
        return []
    rows = payload.get("secrets")
    out: list = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        secret_id = row.get("secret_id")
        provider = row.get("provider")
        if not isinstance(secret_id, str) or not secret_id:
            continue
        if not isinstance(provider, str) or not provider:
            continue
        label = row.get("label")
        case_id = row.get("case_id")
        out.append(
            SecretRow(
                secret_id=secret_id,
                provider=provider,
                case_id=case_id if isinstance(case_id, str) else None,
                label=label if isinstance(label, str) and label else None,
                is_active=bool(row.get("is_active", True)),
            )
        )
    return out


def secrets_list_lines(secrets: list) -> list:
    """The honest one-line-per-active-secret roster for the settings surface --
    provider + optional label, NEVER a vault_ref or key material."""
    lines: list = []
    for row in secrets:
        if not isinstance(row, SecretRow) or not row.is_active:
            continue
        scope = "this Case" if row.case_id else "all Cases"
        line = f"{row.display} ({row.provider}) -- {scope}"
        lines.append(line)
    return lines
