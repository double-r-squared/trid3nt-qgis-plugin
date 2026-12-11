"""``!run`` chat-invocation parser -- PURE (no Qt, no network).

An anchored ``!run`` prefix invokes a tool directly instead of flowing to chat;
a mid-sentence mention does not. Argument values go through
``ast.literal_eval``, never ``eval``, and positional args are rejected."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from typing import Optional

RUN_PREFIX = "!run"

#: The usage line that ``!run help`` and a bare ``!run`` render locally.
USAGE = (
    "!run <tool>(arg=value, ...)  or  !run <tool> {\"arg\": value}  -- invoke a "
    "tool directly (same call the model makes). "
    "Examples: !run geocode_location(query=\"Boulder, Colorado\")  |  "
    "!run usgs.three_dep.one_3_arcsec(bbox=[-85.4, 29.9, -85.3, 30.0], source=\"3dep\"). "
    "To find a name, open the Library panel and search it."
)

#: A tool name, or a source's dotted name (``publisher.dataset.layer``).
_IDENT = r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
_JSON_FORM = re.compile(r"^(" + _IDENT + r")\s+(\{.*\})$", re.DOTALL)
_BARE_NAME = re.compile(r"^" + _IDENT + r"$")


@dataclass
class RunInvocation:
    """Parsed outcome of a ``!run`` message. Exactly one of ``help``, ``error``
    or ``name`` + ``args`` carries the outcome, and only the last one is ever
    sent."""

    help: bool = False
    error: Optional[str] = None
    name: Optional[str] = None
    args: dict = field(default_factory=dict)


def is_run_prefix(text: str) -> bool:
    """True when ``text`` is anchored as a ``!run`` invocation: the exact token
    at the START, followed by whitespace or end-of-string. A mid-sentence
    mention is False."""
    stripped = text.strip()
    if stripped == RUN_PREFIX:
        return True
    return (
        stripped.startswith(RUN_PREFIX + " ")
        or stripped.startswith(RUN_PREFIX + "\t")
        or stripped.startswith(RUN_PREFIX + "\n")
    )


def _syntax_error(detail: str) -> RunInvocation:
    return RunInvocation(error=f"{detail}\n\n{USAGE}")


def _dotted(node: ast.expr) -> Optional[str]:
    """The name an identifier or an attribute chain of identifiers spells, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def parse_run_invocation(text: str) -> Optional[RunInvocation]:
    """Parse composer ``text`` as a ``!run`` invocation. ``None`` means it is
    not one and routes to chat unchanged; otherwise help, a typed local error,
    or a valid ``(name, args)`` intent."""
    stripped = text.strip()
    if not is_run_prefix(stripped):
        return None

    remainder = stripped[len(RUN_PREFIX):].strip()

    if remainder == "" or remainder.lower() == "help":
        return RunInvocation(help=True)

    json_match = _JSON_FORM.match(remainder)
    if json_match is not None:
        name = json_match.group(1)
        try:
            parsed = json.loads(json_match.group(2))
        except (json.JSONDecodeError, ValueError) as exc:
            return _syntax_error(f"could not parse JSON args: {exc}")
        if not isinstance(parsed, dict):
            return _syntax_error("JSON args must be an object (e.g. {\"bbox\": [...]})")
        return RunInvocation(name=name, args=parsed)

    if _BARE_NAME.match(remainder):
        return RunInvocation(name=remainder, args={})

    # Pythonic kwargs form: literal-eval each keyword value; NEVER eval names/calls.
    try:
        tree = ast.parse(remainder, mode="eval")
    except SyntaxError as exc:
        return _syntax_error(f"could not parse tool call: {exc.msg}")

    node = tree.body
    if (called := _dotted(node)) is not None:
        # A name with odd whitespace can land here: treat as a bare call.
        return RunInvocation(name=called, args={})
    if not isinstance(node, ast.Call):
        return _syntax_error("expected a tool call like tool(arg=value, ...)")
    if (called := _dotted(node.func)) is None:
        return _syntax_error("the tool name must be a plain identifier or a dotted path of identifiers")
    if node.args:
        return _syntax_error(
            "positional args are not supported -- use keyword args "
            "(tools are keyword-only), e.g. tool(bbox=[...], source=\"3dep\")"
        )
    args: dict = {}
    for kw in node.keywords:
        if kw.arg is None:
            return _syntax_error("**kwargs unpacking is not supported")
        try:
            args[kw.arg] = ast.literal_eval(kw.value)
        except (ValueError, SyntaxError, TypeError):
            return _syntax_error(
                f"argument {kw.arg!r} must be a literal value "
                "(string, number, list, dict, bool, or null)"
            )
    return RunInvocation(name=called, args=args)
