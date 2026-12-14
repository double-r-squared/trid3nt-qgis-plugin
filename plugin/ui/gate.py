"""Gate logic -- PURE PYTHON (no PyQGIS / PyQt imports).

Everything about the dock's gate cards that is NOT a widget, so each gate's
behaviour is unit-testable without QGIS. A gate the server PAUSES a turn on
always has an answer that closes it: unanswerable means a hung turn."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

__all__ = [
    "CodeExecRequest",
    "CodeExecResult",
    "GateRequest",
    "SecretRow",
    "ToolCandidate",
    "ToolCandidatesRequest",
    "answered_line",
    "code_exec_result_chip",
    "code_exec_result_lines",
    "is_yes_no",
    "parse_code_exec_request",
    "parse_gate_request",
    "parse_secrets_list",
    "parse_tool_candidates",
    "resolve_code_exec_decision",
    "resolve_tool_choice",
    "secrets_list_lines",
    "tool_choice_summary",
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


# The approval rides the gate-answer envelope with ``gate_id`` = ``code_exec_id``; the server fail-closes all but ``yes``.


@dataclass
class CodeExecRequest:
    """Parsed ``code-exec-request`` payload (defensive; raw kept)."""

    code_exec_id: str
    python_code: str
    rationale: str = ""
    raw: dict = field(default_factory=dict)


def parse_code_exec_request(payload: dict) -> Optional[CodeExecRequest]:
    """Parse a ``code-exec-request`` payload; None when it carries no id to
    confirm against, or NO CODE -- approving unseen code is exactly what this
    gate exists to prevent."""
    if not isinstance(payload, dict):
        return None
    code_exec_id = payload.get("code_exec_id")
    if not isinstance(code_exec_id, str) or not code_exec_id:
        return None
    python_code = payload.get("python_code")
    if not isinstance(python_code, str) or not python_code.strip():
        return None
    rationale = payload.get("rationale")
    return CodeExecRequest(
        code_exec_id=code_exec_id,
        python_code=python_code,
        rationale=rationale if isinstance(rationale, str) else "",
        raw=payload,
    )


def resolve_code_exec_decision(approve: bool) -> str:
    """Map the card's Run or Deny click to the gate-answer: ``yes`` or ``no``."""
    return "yes" if approve else "no"


# Candidates arrive ranked best-first and MAY be empty on a retrieval degrade (free text and
# let-agent-decide only). The reply carries exactly one of: a candidate pick, typed guidance, neither.


@dataclass
class ToolCandidate:
    """One ranked candidate row (defensive parse of the contract shape)."""

    tool_name: str
    summary: str = ""
    score: float = 0.0


@dataclass
class ToolCandidatesRequest:
    """Parsed ``tool-candidates`` payload (defensive; raw kept)."""

    request_id: str
    stage_label: str = ""
    candidates: list = field(default_factory=list)  # list[ToolCandidate]
    reason: str = ""
    timeout_s: float = 0.0
    raw: dict = field(default_factory=dict)

    @property
    def reason_note(self) -> str:
        """The honest one-liner under the title: WHY the agent is asking
        (never invented client-side -- keyed off the closed contract enum,
        with an empty fallback for a defensively-parsed envelope)."""
        if self.reason == "ambiguity":
            return "The top matches are nearly tied -- your pick avoids a wrong turn."
        if self.reason == "ask_mode":
            return "Ask mode: confirm which tool runs for this step."
        return ""


def parse_tool_candidates(payload: dict) -> Optional[ToolCandidatesRequest]:
    """Parse a ``tool-candidates`` payload; None without a ``request_id``. A
    row with no usable ``tool_name`` is SKIPPED, and an empty surviving list is
    legal -- free text and let-agent-decide still answer the card."""
    if not isinstance(payload, dict):
        return None
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        return None
    rows = payload.get("candidates")
    candidates: list = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get("tool_name")
            if not isinstance(name, str) or not name:
                continue
            summary = row.get("summary")
            score = row.get("score")
            candidates.append(
                ToolCandidate(
                    tool_name=name,
                    summary=summary if isinstance(summary, str) else "",
                    score=(
                        float(score)
                        if isinstance(score, (int, float))
                        and not isinstance(score, bool)
                        else 0.0
                    ),
                )
            )
    stage_label = payload.get("stage_label")
    reason = payload.get("reason")
    timeout_s = payload.get("timeout_s")
    return ToolCandidatesRequest(
        request_id=request_id,
        stage_label=stage_label if isinstance(stage_label, str) else "",
        candidates=candidates,
        reason=reason if isinstance(reason, str) else "",
        timeout_s=(
            float(timeout_s)
            if isinstance(timeout_s, (int, float)) and not isinstance(timeout_s, bool)
            else 0.0
        ),
        raw=payload,
    )


def resolve_tool_choice(
    picked_tool: Optional[str], free_text: Optional[str]
) -> tuple:
    """Normalize the card's state to ``(tool_name, free_text)``, exactly ONE
    of the three legal shapes. A picked candidate wins outright and any stray
    free text is dropped, so both are never sent together."""
    if isinstance(picked_tool, str) and picked_tool:
        return (picked_tool, None)
    if isinstance(free_text, str) and free_text.strip():
        return (None, free_text.strip())
    return (None, None)


def tool_choice_summary(tool_name: Optional[str], free_text: Optional[str]) -> str:
    """The folded chip line for an ANSWERED picker card. The unanswered
    timeout fold is a different card state and is not built here."""
    if tool_name:
        return f"picked {tool_name}"
    if free_text:
        return "sent guidance to the agent"
    return "agent decided"


# The outcome of the session-run code, joined to its approving card by ``code_exec_id``; the status is never dressed up.


@dataclass
class CodeExecResult:
    """What the session produced for one approved snippet."""

    code_exec_id: str
    status: str
    stdout_tail: str = ""
    stderr_tail: str = ""
    result: Optional[dict] = None
    truncated: bool = False
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def code_exec_result_chip(result: CodeExecResult) -> str:
    """The one-line state chip the approved code-exec card folds to once the
    run outcome lands -- the HONEST terminal status (a blocked/timeout run is
    never dressed up as ok), with the duration when non-trivial."""
    status_word = {
        "ok": "succeeded",
        "error": "errored",
        "timeout": "timed out",
        "blocked": "blocked",
    }.get(result.status, result.status)
    line = f"Code run: {status_word}"
    if result.duration_s > 0:
        line += f" ({result.duration_s:g}s)"
    if result.truncated:
        line += " -- output truncated"
    return line


def code_exec_result_lines(result: CodeExecResult) -> list:
    """The honest body lines for the code-exec result (the tails + a result
    descriptor summary) -- every value is a structured envelope field."""
    lines: list = []
    if result.result and "value" in result.result:
        lines.append(f"Result: {result.result['value']!r}"[:400])
    if result.stdout_tail.strip():
        lines.append("stdout: " + result.stdout_tail.strip())
    if result.stderr_tail.strip():
        lines.append("stderr: " + result.stderr_tail.strip())
    return lines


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
