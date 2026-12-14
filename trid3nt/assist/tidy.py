"""Present a case script's model declarations: ``format`` orders them, ``fold`` replaces a chain with its held file.

Only the model's declaration statements change; every other line is the person's. Nothing is deleted: a fold copies
the script it rewrites to ``case.source.py`` first."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from trid3nt.errors import DeclarationError

from .source import Source, _assignment, _bytes, _write

if TYPE_CHECKING:
    from trid3nt.workspace.model import Model

HELD = "case.source.py"
_MODES = ("format", "fold")


def tidy(model: Model, mode: str) -> str:
    """Tidy the model's declarations in its case script -> the unified diff of what changed, empty when nothing did."""
    from .codegen import _script_name

    if mode not in _MODES:
        raise DeclarationError(f"tidy takes {' or '.join(map(repr, _MODES))}, not {mode!r}.", error_code="TIDY_MODE")
    path = model._case.root / _script_name(model._template.upstream)
    original = _bytes(path)
    if original is None:
        raise DeclarationError(f"The case holds no {path.name} to tidy.", error_code="TIDY_NO_SCRIPT")
    source = Source(path, original, original)
    if mode == "format":
        _format(source, model)
        source.write()
    else:
        _fold(source, model)
    return source.diff


def _order(model: Model, name: str) -> int:
    rows = [row.name for row in model._workflow.inputs]
    try:
        return rows.index(model._held(name)[0])
    except Exception:  # noqa: BLE001 - a name the template does not list sorts after those it does
        return len(rows)


def _format(source: Source, model: Model) -> None:
    """Make the model's declarations contiguous, in the template's input order. A declaration's comment lines and its
    trailing comment travel with it; the lines between declarations stay, ahead of the group."""
    lines = source.body.decode().splitlines(keepends=True)
    blocks: list[tuple[int, int, str, ast.stmt]] = []
    for statement in source.statements():
        found = _assignment(statement)
        if found is None:
            continue
        if any(isinstance(node, ast.Name) and node.id == "m" for node in ast.walk(found[1])):
            raise DeclarationError(f"case.py:{statement.lineno}: a declaration that reads the model cannot be "
                                   "reordered.", error_code="TIDY_ORDER_DEPENDENT")
        start = statement.lineno - 1
        while start > 0 and lines[start - 1].lstrip().startswith("#") and not lines[start - 1].lstrip().startswith("# %%"):
            start -= 1
        blocks.append((start, statement.end_lineno, found[0], statement))
    if len(blocks) < 2:
        return
    for before, after in zip(blocks, blocks[1:]):
        if after[0] < before[1]:
            raise DeclarationError(f"case.py:{after[3].lineno}: two declarations share a line.",
                                   error_code="TIDY_UNSUPPORTED_LAYOUT")
    moved = {index for start, end, *_ in blocks for index in range(start, end)}
    group = [line for _, _, _, _, line in sorted(
        ((_order(model, name), position, start, end, "".join(lines[start:end]))
         for position, (start, end, name, _) in enumerate(blocks)), key=lambda row: row[:2])]
    group = [text if text.endswith("\n") else text + "\n" for text in group]
    last = blocks[-1][1]
    rest_before = [line for index, line in enumerate(lines[:last]) if index not in moved]
    source.body = "".join([*rest_before, *group, *lines[last:]]).encode()


def _fold(source: Source, model: Model) -> None:
    from trid3nt.workspace.link_lock import graphs
    from trid3nt.workspace.lock import Lock

    case_root = source.path.parent
    held = case_root / HELD
    if held.exists():
        raise DeclarationError(f"{HELD} already holds a script; move it before folding again.",
                               error_code="TIDY_SOURCE_HELD")
    graph = graphs(Lock(case_root).data).get(model._template.key)
    if not graph or not graph.get("links"):
        raise DeclarationError("Run the model's plan first: a fold replaces a chain by the file its lock holds.",
                               error_code="TIDY_NO_PLAN")
    rows = graph["links"]
    assigned = source.assignments()
    edits, final = [], set()
    for name, address in graph.get("slots", {}).items():
        row = rows.get(address) or {}
        where = (row.get("locations") or {}).get(row.get("primary"))
        node = model._chains.get(name)
        if (name in assigned and where and node is not None and node.form is None
                and (case_root / where).is_file()):
            edits.append((assigned[name], repr(where)))
            final.add(address)
    if not edits:
        raise DeclarationError("No chain result is held in the case: raise RETENTION and run the plan again, then "
                               "fold.", error_code="TIDY_NOTHING_HELD")
    source.replace(edits)
    kept = [f"# kept: {path} ({address})" for address, row in rows.items() if address not in final
            for path in row.get("files", {})]
    if kept:
        source.body = source.body.rstrip(b"\n") + b"\n\n" + "\n".join(kept).encode() + b"\n"
    _write(held, source.original)
    try:
        source.write()
    except Exception:
        held.unlink(missing_ok=True)
        raise
