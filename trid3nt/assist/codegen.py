"""Render a reviewed SDK fill as an independently checked case script."""

from __future__ import annotations

import ast
import asyncio
import hashlib
import inspect
import json
import keyword
import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Mapping, get_args, get_origin

from trid3nt import case
from trid3nt.errors import DeclarationError, DeclarativeError
from trid3nt.inputs.chain import Link, Site
from trid3nt.inputs.input import Find
from trid3nt.workspace import Form, Model
from trid3nt.workspace.checklist import of_error
from trid3nt.runtime.fill import SourceRequest
from .source import Source, _bytes, _call_on, _model_conflict

__all__ = ["Script", "check_lines"]


@dataclass(frozen=True)
class Script:
    """A checked declaration draft or its typed refusal."""

    text: str = ""
    checked: bool = False
    refusal: tuple[str, str] | None = None
    check_code: str | None = None
    model_version: str | None = None
    configuration: dict[str, Any] | None = None


def draft(model: Model, values: Mapping[str, Any], form: Form) -> Source:
    """Render the first case script or keep the exact existing source as the edit base."""
    path = model._case.root / _script_name(model._template.upstream)
    original = _bytes(path)
    if original is not None:
        source = Source(path, original, original)
        if (owner := source.owner()) is not None and owner != model._template.upstream:
            _model_conflict()
        return source
    return _render_source(model, values, form)


def template_selection_script(path: Path, original: bytes | None, intent: str, rank: int,
                              template: str) -> Source:
    """Build the exact declaration selected on the review card."""
    if original is not None:
        source = Source(path, original, original)
        if source.owner() not in (None, template):
            _model_conflict()
        return source
    body = "\n".join(["# %% Case", *_CASE_HEADER,
                      f"m = c.model({intent!r}).pick({rank!r})", _RUN]).encode()
    return Source(path, None, body)


def blank_script(path: Path) -> Source:
    """A case script that declares the case and no model yet."""
    return Source(path, None, "\n".join(["# %% Case", *_CASE_HEADER, ""]).encode())


def _render_source(model: Model, values: Mapping[str, Any], form: Form) -> Source:
    path = model._case.root / _script_name(model._template.upstream)
    recipe = "\n".join(["# %% Case", *_CASE_HEADER,
                         f"m = c.model({model._template.upstream!r})", _RUN]).encode()
    rendered = _render(model._template.upstream, model, values, form).encode()
    run_section = rendered[rendered.index(b"# %% Run"):]
    _, template_source = model._case.lock.template_source(model._template.sha256)
    template_script = Source(path, None, template_source)
    if template_script.owner() is not None:
        header = "\n".join([*_CASE_HEADER, "from trid3nt import find", ""])
        recipe = header.encode() + template_source + b"\n" + run_section
        source = Source(path, None, recipe)
        constructor, = source.constructors()
        source.replace([(constructor, f"c.model({model._template.upstream!r})")])
        source.overlay(Source(path, None, rendered))
    else:
        source = Source(path, None, recipe)
        source.body = rendered
    _qualify_carrier_assignments(source, model)
    return source


def _qualify_carrier_assignments(source: Source, model: Model) -> None:
    from trid3nt.runtime.sheet import Keyword
    from .source import _assignment

    edits = []
    bodies = {name.partition(":")[0].strip().lower() for name in model._keywords if ":" in name}
    carrier = model._workflow.bodies()[:1]
    for statement in source.statements():
        assignment = _assignment(statement)
        if assignment is None:
            continue
        name, _ = assignment
        if ":" in name:
            continue
        target = statement.targets[0] if isinstance(statement, ast.Assign) else statement.target
        try:
            held = model._workflow.input(name)
        except DeclarativeError:
            # A name two bodies of the run spell refuses bare, and the carrier's own spelling is what a statement without a qualifier meant.
            try:
                held = model._workflow.input(f"{carrier[0]}: {name}") if carrier else None
            except DeclarativeError:
                continue
            if isinstance(held, Keyword) and held.carried:
                edits.append((target, f"m[{f'{held.body.MODULE}: {held.name}'!r}]"))
            continue
        if not isinstance(held, Keyword) or not held.carried:
            continue
        for body in bodies:
            if body == held.body.MODULE:
                continue
            try:
                other = model._workflow.input(f"{body}: {held.name}")
            except DeclarativeError:
                continue
            if isinstance(other, Keyword):
                edits.append((target, f"m[{f'{held.body.MODULE}: {held.name}'!r}]"))
                break
    source.replace(edits)


def _assign_values(model: Model, values: Mapping[str, Any]) -> dict[str, Any]:
    inputs = dict(values)
    keywords = inputs.pop("keywords", {}) or {}
    picks = inputs.pop("picks", {}) or {}
    inputs.pop("strict", None)
    return {**inputs, **{name: {"source": value} for name, value in picks.items()}, **keywords}


def _statements(model: Model) -> dict[str, Any]:
    from trid3nt.inputs.point import Point

    stated = {name: [value.lon, value.lat] if isinstance(value, Point) else value
              for name, value in model._stated.items()}
    return {**stated, **model._segment,
            **({"time_limit": model._time_limit} if model._time_limit is not None else {}),
            **({"initial_state": model.initial_state} if model.initial_state is not None else {}),
            "keywords": dict(model._keywords)}


def check_owner(model: Model) -> None:
    path = model._case.root / _script_name(model._template.upstream)
    if (original := _bytes(path)) is not None:
        source = Source(path, original, original)
        if (owner := source.owner()) is not None and owner != model._template.upstream:
            _model_conflict()


def pin_empty(model: Model, state: Any) -> bool:
    """Pin searched empty inputs in the case script before its deck is retained."""
    empty = [row.name for row in model._workflow.inputs
             if row.empty_allowed and row.name not in model._stated
             and (verdict := state.inputs.get(row.name)) is not None
             and verdict.state == "accepted" and verdict.value is None]
    if not empty:
        return False
    path = model._case.root / _script_name(model._template.upstream)
    original = _bytes(path)
    source = (Source(path, original, original) if original is not None
              else draft(model, _statements(model), Form({}, ready=False)))
    if (owner := source.owner()) is not None and owner != model._template.upstream:
        _model_conflict()
    assignments = source.assignments()
    edits = [(assignments[name], "None  # none within the domain")
             for name in empty if name in assignments]
    source.replace(edits)
    source.insert([f"{_target(name)} = None  # none within the domain"
                   for name in empty if name not in assignments])
    source.write()
    for name in empty:
        model[name] = None
        model._statements[name] = {"file": path.name, "line": 1}
    return True


def pin_missing_aquifer(model: Model, state: Any) -> None:
    from trid3nt.inputs.slots import CONDUCTIVITY, THICKNESS, WATER_TABLE

    missing = []
    for row in model._workflow.inputs:
        verdict = state.inputs.get(row.name)
        if row.slot not in (CONDUCTIVITY, THICKNESS, WATER_TABLE) or verdict is None \
                or verdict.code != "DATA_NEED_UNMATCHED" or row.name in model._stated:
            continue
        original = model._base_workflow.input(row.name)
        chain = model._chains.get(row.name)
        if chain is not None and chain is not original.default:
            continue
        planned = model._plan.get(row.name)
        if planned is not None and (not isinstance(planned, Find)
                                    or planned.options.get("of") != original.observes):
            continue
        missing.append(row.name)
    if not missing:
        return
    path = model._case.root / _script_name(model._template.upstream)
    original = _bytes(path)
    source = (Source(path, original, original) if original is not None
              else draft(model, {**_statements(model), **{name: Ellipsis for name in missing}}, Form({}, ready=False)))
    if original is None:
        from trid3nt.workspace.lock import Lock

        source.insert(_link_lines(model, Lock(model._case.root), exclude=set(missing)))
    if (owner := source.owner()) is not None and owner != model._template.upstream:
        _model_conflict()
    assignments = source.assignments()
    source.replace([(assignments[name], "...") for name in missing if name in assignments])
    source.insert([f"{_target(name)} = ..." for name in missing if name not in assignments])
    from trid3nt.assist.selection import Choice
    from trid3nt.runtime.chains import _addresses

    choices = [node.action for node in _addresses(model._chains)[0] if isinstance(node.action, Choice)]
    if original is not None:
        revision = hashlib.sha256(original).hexdigest()
        if any(choice.site is not None and Path(choice.site[0]).resolve() == path
               and choice.revision != revision for choice in choices):
            raise DeclarationError("case.py changed before link selection.", error_code="CASE_SCRIPT_CHANGED")
    replay = source.model(model._template.key) if choices else None
    source.write()
    if replay is not None:
        model._adopt(replay)
    for name in missing:
        model._chains.pop(name, None)
        model._plan.pop(name, None)
        model[name] = Ellipsis


async def materialize(model: Model, form: Form) -> None:
    """Write the run's declarations and verify a translated model against its staged deck."""
    from trid3nt.workspace.lock import Lock

    if (not form.ready or not form.checked or form.deck is None or model._template.path != "called"
            or model._template.key != model._template.upstream):
        return
    path = model._case.root / _script_name(model._template.upstream)
    original = _bytes(path)
    if original is None:
        try:
            seed = model._case.model(model._template.upstream)
            statements = _statements(model)
            choices = {name: requests for name, requests in form.choices.items()
                       if name not in model._chains and name not in model._plan}
            source = draft(seed, statements, replace(form, choices=choices))
            if not model.strict:
                source.body = source.body.replace(b"parent, strict=True)", b"parent)", 1)
            source.insert(_link_lines(model, Lock(model._case.root)))
        except DeclarationError as refused:
            if refused.error_code != "CODEGEN_LITERAL_UNSUPPORTED":
                raise
            return
        replay = source.model(model._template.upstream)
        if model.version != replay.version:
            digest, refusal = await asyncio.to_thread(_check, source)
            if refusal:
                raise DeclarationError(refusal[1], error_code=refusal[0])
            if digest != form.deck.sha256:
                raise DeclarationError("The script's deck differs from the checked deck.",
                                       error_code="CODEGEN_DECK_MISMATCH")
        source.write()
        return
    source = Source(path, original, original)
    assigned = source.assignments()
    picked = {name: requests for name, requests in form.choices.items()
              if name not in model._chains and name not in model._plan and name not in model._stated
              and isinstance(line := assigned.get(name), ast.Call) and ast.unparse(line.func) == "find"}
    if not (picked or model._chains or model._segment or model._initial_state is not None
            or model._time_limit is not None or any(site["file"] == path.name for site in model._statements.values())):
        return
    if (owner := source.owner()) is not None and owner != model._template.upstream:
        _model_conflict()
    _segment_lines(source, model)
    missing = {name: link for name, link in model._chains.items()
               if name not in source.assignments() and link is model._workflow.input(name).default}
    if missing:
        source.insert(_link_lines(model, Lock(model._case.root), slots=missing))
    if picked:
        seed = model._case.model(model._template.upstream)
        lines = [row for name, requests in picked.items() for row in _source_lines(seed, name, None, requests)]
        source.overlay(Source(path, None, "\n".join(lines).encode()))
        digest, refusal = await asyncio.to_thread(_check, source)
        if refusal:
            raise DeclarationError(refusal[1], error_code=refusal[0])
        if digest != form.deck.sha256:
            raise DeclarationError("The script's deck differs from the checked deck.",
                                   error_code="CODEGEN_DECK_MISMATCH")
    source.write()


def _segment_lines(source: Source, model: Model) -> None:
    controls = {**model._segment, **({"time_limit": model._time_limit} if model._time_limit is not None else {})}
    edits = []
    tree = source.tree()
    main = next((node for node in tree.body if isinstance(node, ast.If)
                 and ast.unparse(node.test) == "__name__ == '__main__'"), None)
    calls = [node for node in ast.walk(main) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and isinstance(node.func.value, ast.Name) and node.func.value.id == "m" and node.func.attr == "run"] if main else []
    if calls:
        args = ", ".join(f"{name}={_literal(value)}" for name, value in controls.items())
        edits.append((calls[-1], f"m.run({args})"))
    initial = model.initial_state
    assignment = source.assignments().get("initial_state")
    if initial is not None:
        if not initial.run_id:
            raise DeclarationError("initial_state needs its source run id for replay.", error_code="RUN_STATE_INVALID")
        expression = f"c.runs[{initial.run_id!r}].state()"
        if assignment is not None:
            edits.append((assignment, expression))
    source.replace(edits)
    if initial is not None and assignment is None:
        source.insert([f"m.initial_state = {expression}"])


def _link_lines(model: Model, lock: Any, *, slots: Mapping[str, Link] | None = None,
                exclude: set[str] = frozenset()) -> list[str]:
    from trid3nt.runtime.chains import _addresses
    from trid3nt.workspace.link_lock import graphs

    addressed = {name: link for name, link in (model._chains if slots is None else slots).items()
                 if name not in exclude}
    addresses, _ = _addresses(addressed)
    variables = {node: "link_" + "".join(c if c.isalnum() else "_" for c in address)
                 for node, address in addresses.items()}
    graph = graphs(lock.data).get(model._template.key, {}).get("links", {})
    lines = []

    def argument(value: Any) -> str:
        from trid3nt.assist.selection import Choice
        from trid3nt.inputs.chain import DeclarationRegion
        from trid3nt.inputs.input import Input

        if isinstance(value, Choice):
            return repr(value.argument)
        if isinstance(value, (Input, DeclarationRegion)):
            return f"m.inputs.{value.name}"
        return variables[value] if isinstance(value, Link) else _literal(value)

    def find_call(head: Find) -> str:
        args = ", ".join(f"{name}={argument(value)}" for name, value in head.options.items())
        expr = f"find({args})"
        return expr

    if slots is None:
        for name, head in model._plan.items():
            if name not in exclude:
                lines.append(f"{_target(name)} = {find_call(head) if isinstance(head, Find) else _literal(head)}")
    for node, address in addresses.items():
        comment = ""
        if node.kind == "find":
            expr = find_call(node.head)
            if node.to is not None:
                expr = expr.replace("find(", f"find(to={_literal(str(node.to))}, ", 1)
        else:
            kwargs = dict(node.args)
            if node.kind == "fetch":
                row = graph.get(address, {})
                action = argument(row.get("source", node.action))
                if row:
                    comment = f"  # ranked {row['rank']} of {row['count']}"
            elif isinstance(node.action, str):
                action = repr(node.action)
            elif hasattr(node.action, "rank"):
                action = argument(node.action)
            else:
                fn = node.action
                module, name = getattr(fn, "__module__", ""), getattr(fn, "__qualname__", "")
                if module == "__main__" or not name.isidentifier() or not all(part.isidentifier() for part in module.split(".")):
                    raise DeclarationError("Declare the callable in case.py.", error_code="CODEGEN_LITERAL_UNSUPPORTED")
                lines.append(f"from {module} import {name}")
                action = name
                if node.libraries:
                    kwargs["libraries"] = node.libraries
            if node.to is not None:
                kwargs["to"] = str(node.to)
            args = ", ".join([action, *(f"{name}={argument(value)}" for name, value in kwargs.items())])
            parent = variables[node.parent]
            if node.choice_query:
                parent += f".find({node.choice_query!r})"
            expr = f"{parent}.{node.kind}({args})"
        lines.append(f"{variables[node]} = {expr}{comment}")
    lines.extend(f"{_target(name)} = " +
                 (f"trid3nt.inputs.{node.form.__name__}({variables[node]})" if node.form else variables[node])
                 for name, node in addressed.items())
    return (["from trid3nt import find", *lines]
            if model._chains or any(isinstance(value, Find) for value in model._plan.values()) else lines)


@dataclass(frozen=True)
class Gap:
    owner: Link | Find
    argument: str

    @property
    def site(self) -> Site | None:
        return self.owner.site

    @property
    def verb(self) -> str:
        return self.owner.kind if isinstance(self.owner, Link) else "find"


class LinkFix(Exception):
    retryable = True

    def __init__(self, node: Link, value: Any) -> None:
        self.node = node
        self.value = value


class DatumFix(Exception):
    retryable = True

    def __init__(self, node: Link, branch: str, target: str, at: Any) -> None:
        self.node, self.branch, self.target, self.at = node, branch, target, at


def fix_link(root: Path, node: Link, refusal: Exception) -> LinkFix | None:
    """Write the suggested point to the link's direct at argument."""
    from trid3nt.inputs.review import resolve_input_gate_mode

    hint = getattr(refusal, "hint", None)
    if (getattr(refusal, "error_code", None) != "DELINEATE_WATERSHED_POINT_NOT_VIABLE"
            or not getattr(refusal, "suggestions", None) or not hint or "at" not in node.args
            or resolve_input_gate_mode() != "auto"):
        return None
    path = root / "case.py"
    original = _bytes(path)
    if original is None:
        return None
    source = Source(path, original, original)
    argument = _argument(source, Gap(node, "at"), literal=False)
    if argument is None:
        return None
    value = [hint["lon"], hint["lat"]]
    source.replace([(argument, _literal(value))])
    source.write()
    return LinkFix(node, value)


def chain_gaps(node: Link | Find) -> list[Gap]:
    seen: set[int] = set()
    found = []

    def visit(value: Any) -> None:
        if not isinstance(value, (Link, Find)) or id(value) in seen:
            return
        seen.add(id(value))
        if isinstance(value, Link):
            visit(value.parent)
            args = dict(value.args)
            if value.action is Ellipsis:
                args["source" if value.kind == "fetch" else "fn"] = Ellipsis
            if value.to is Ellipsis:
                args["to"] = Ellipsis
        else:
            args = value.options
        for name, arg in args.items():
            if arg is Ellipsis:
                found.append(Gap(value, name))
            else:
                visit(arg)

    visit(node)
    return found


def _argument(source: Source, gap: Gap, *, literal: bool = True) -> ast.expr | None:
    call = _call_on(source, gap.site, gap.verb)
    if call is None:
        return None
    arg = next((kw.value for kw in call.keywords if kw.arg == gap.argument), None)
    if arg is None and call.args and gap.argument in {"fn", "source", "data_class"}:
        arg = call.args[0]
    if literal and (not isinstance(arg, ast.Constant) or arg.value is not Ellipsis):
        return None
    return arg


def _missing_error(path: Path, node: ast.expr | None, expected: str, blocked: list[str],
                   site: Site | None) -> DeclarationError:
    line = node.lineno if node is not None else site[1] if site else 1
    column = 1 if node is None else node.col_offset + 1
    return DeclarationError(f"{path.name}:{line}:{column}: state {expected}. Blocks {', '.join(blocked)}.",
                            error_code="CASE_VALUE_REQUIRED")


async def _ask(model: Model, name: str, expected: str, check: Any) -> Any:
    from trid3nt_contracts.payload_warning import ParamSheet, ParamSheetRow
    from trid3nt.inputs.review import gate_input_review, has_asker

    if not has_asker():
        return Ellipsis
    tool = model._template.upstream
    taken = Ellipsis

    async def revise(values: Mapping[str, Any]) -> None:
        nonlocal taken
        if name in values and values[name] is not None:
            taken = await check(values[name])

    result = await gate_input_review(
        tool_name=tool, entries=[], params={}, mode="user_gated",
        param_sheet=ParamSheet(workflow=tool, rows=[ParamSheetRow(name=name, desc=expected[:512])]),
        apply_revision=revise, blocked=lambda: name if taken is Ellipsis else None)
    if result.proceed and name in result.params and taken is Ellipsis:
        return await check(result.params[name])
    return taken if result.proceed else Ellipsis


async def resolve_gaps(model: Model, collect: list[Any] | None = None) -> None:
    """Fill exact declaration spans where a model or its links read Ellipsis. A gap nothing answers refuses
    ``CASE_VALUE_REQUIRED``; with ``collect`` it is a needs-value row appended there instead, one per name it holds."""
    from trid3nt.assist.selection import Choice
    from trid3nt.inputs.point import Point, point as as_point
    from trid3nt.runtime.chains import _addresses
    from trid3nt.workspace.model import _checked_row

    links = [*model._chains.items(), *model._scratch.items(),
             *((name, value) for name, value in model._plan.items() if isinstance(value, Find))]
    gaps: dict[tuple[int, str], tuple[Gap, list[str]]] = {}
    for name, link in links:
        for gap in chain_gaps(link):
            gaps.setdefault((id(gap.owner), gap.argument), (gap, []))[1].append(name)
    if not model._missing and not gaps:
        return

    path = model._case.root / "case.py"
    original = _bytes(path)
    if original is None:
        sites = [details[2] for details in model._missing.values()]
        sites.extend(gap.site for gap, _ in gaps.values() if gap.site is not None)
        local = {Path(site[0]).resolve() for site in sites}
        recipe_path = next(iter(local)) if len(local) == 1 else None
        if recipe_path is not None and recipe_path.is_relative_to(path.parent) and recipe_path.is_file():
            recipe = recipe_path.read_bytes()
        else:
            missing = {name: Ellipsis for name, _, _ in model._missing.values()}
            source = draft(model, {**_statements(model), **missing}, Form({}))
            recipe = source.body
        source = Source(path, None, recipe)
        source.write()
        source.original = source.body
    else:
        source = Source(path, original, original)

    selections = [node.action for node in _addresses(model._chains)[0] if isinstance(node.action, Choice)]
    if selections and any(choice.revision != hashlib.sha256(source.body).hexdigest() for choice in selections):
        raise DeclarationError("case.py changed before link selection.", error_code="CASE_SCRIPT_CHANGED")

    edits, stated, refused, rows = [], {}, [], []
    for name, row, site in tuple(model._missing.values()):
        expr = source.assignments().get(name)
        if not isinstance(expr, ast.Constant) or expr.value is not Ellipsis:
            expr = None
        shape = getattr(row, "type", None)
        expected = f"{name} ({getattr(row, 'desc', '') or getattr(getattr(row, 'slot', None), 'desc', '') or getattr(shape, '__name__', None) or 'declared value'})"

        async def take(value: Any) -> Any:
            if shape is Point:
                value = await as_point(value, label=name)
                value = [value.lon, value.lat]
            if row.is_row:
                _checked_row(row, value)
            else:
                row.accept(value)
            _literal(value)
            return value

        value = await _ask(model, name, expected, take) if expr is not None else Ellipsis
        if value is Ellipsis:
            refused.append(error := _missing_error(path, expr, expected, [name], site))
            rows.append((name, error))
            continue
        edits.append((expr, _literal(value)))
        stated[name] = value

    answers = {}
    for key, (gap, blocked) in gaps.items():
        expr = _argument(source, gap)
        at = gap.argument == "at"
        expected = f"{gap.verb}.{gap.argument}" + (" (longitude, latitude)" if at else "")
        annotation = _annotation(gap)
        if annotation is not inspect.Parameter.empty and not at:
            expected += f" ({getattr(annotation, '__name__', annotation)})"

        async def take_arg(raw: Any) -> Any:
            if at:
                value = await as_point(raw, label="at")
                return [value.lon, value.lat]
            if isinstance(annotation, type) and not isinstance(raw, annotation):
                raise DeclarationError(f"State {expected}.", error_code="CASE_VALUE_REFUSED")
            if isinstance(gap.owner, Link) and gap.verb == "fetch" and gap.argument in gap.owner.args:
                from trid3nt.sources._router.registration import get_spec
                from trid3nt.sources._router.router import validate_options

                if spec := get_spec(gap.owner.action):
                    validate_options(spec, {gap.argument: raw})
            _literal(raw)
            return raw

        value = await _ask(model, gap.argument, expected, take_arg) if expr is not None else Ellipsis
        if value is Ellipsis:
            refused.append(error := _missing_error(path, expr, expected, blocked, gap.site))
            rows.extend((name, error) for name in blocked)
            continue
        edits.append((expr, _literal(value)))
        answers[key] = value

    if edits:
        source.replace(edits)
        replay = source.model(model._template.key) if selections else None
        source.write()
        for name, value in stated.items():
            model[name] = value
        replace_links(model, answers)
        if replay is not None:
            model._adopt(replay)
    if collect is not None:
        collect.extend(of_error(name, error.error_code, str(error)) for name, error in rows)
    elif refused:
        raise DeclarationError("\n".join(map(str, refused)), error_code="CASE_VALUE_REQUIRED")


def _annotation(gap: Gap) -> Any:
    if isinstance(gap.owner, Link) and callable(gap.owner.action):
        try:
            parameter = inspect.signature(gap.owner.action, eval_str=True).parameters.get(gap.argument)
        except (TypeError, ValueError, NameError):
            return inspect.Parameter.empty
        if parameter is not None:
            held = parameter.annotation
            return get_args(held)[0] if get_origin(held) is Annotated else held
    return inspect.Parameter.empty


def replace_links(model: Model, answers: Mapping[tuple[int, str], Any]) -> None:
    rebuilt: dict[int, Link | Find] = {}

    def rebuild(node: Link | Find) -> Link | Find:
        if id(node) in rebuilt:
            return rebuilt[id(node)]
        args = node.args if isinstance(node, Link) else node.options
        values = {name: answers.get((id(node), name), rebuild(value) if isinstance(value, (Link, Find)) else value)
                  for name, value in args.items()}
        if isinstance(node, Link):
            value = replace(node, parent=rebuild(node.parent), args=values,
                            action=answers.get((id(node), "source" if node.kind == "fetch" else "fn"), node.action),
                            to=answers.get((id(node), "to"), node.to))
        else:
            value = replace(node, options=values)
        rebuilt[id(node)] = value
        return value

    for name, node in model._chains.items():
        model._chains[name] = rebuild(node)
    for name, head in model._plan.items():
        if isinstance(head, Find):
            model._plan[name] = rebuild(head)
    for name, node in model._scratch.items():
        model._scratch[name] = rebuild(node)


_VERIFY = """\
import ast, json, runpy, sys
sys.modules["trid3nt_harness"] = None
sys.modules["trid3nt_server"] = None
from trid3nt.settings import bind_run
bind_run(json.load(sys.stdin))
scope = runpy.run_path(sys.argv[1])
tree = ast.parse(open(sys.argv[1], encoding="utf-8").read())
calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
         and isinstance(n.func.value, ast.Name) and n.func.value.id == "m" and n.func.attr == "run"]
args = {k.arg: eval(compile(ast.Expression(k.value), sys.argv[1], "eval"), scope)
        for k in (calls[-1].keywords if calls else []) if k.arg in {"until_step", "until_time", "time_limit"}}
form = scope["m"].run(plan=True, **args).form
result = (form.deck.sha256 if form.ready and form.checked and form.deck else None, form.refusal)
print(json.dumps(result))
"""

_RUN = """
# %% Run
if __name__ == "__main__":
    result = m.run()
    if result.code:
        raise SystemExit(result.code)
    print(result.run_id)
"""

_CASE_HEADER = (
    "from pathlib import Path", "import trid3nt", "",
    "c = trid3nt.case(Path(__file__).resolve().parent, strict=True)",
)


def check_lines(template: str, values: Mapping[str, Any], form: Form, *,
                case_dir: str | os.PathLike[str]) -> Script:
    """Check the generated statements through a fresh SDK Model and return an unpublished draft."""
    c = case(case_dir, strict=True)
    if template not in c.templates():
        return _refused("CODEGEN_TEMPLATE_UNREGISTERED", "Select a registered template.")
    try:
        model = c.model(template)
        source = _render_source(model, values, form)
        if not form.ready or not form.checked or form.deck is None:
            code = form.refusal[0] if form.refusal else "CODEGEN_DECK_MISSING"
            return _refused(code, "Generation requires a ready, checked deck.")
        model = source.model(template)
    except Exception as error:
        if getattr(error, "error_code", None) is None:
            raise
        return _refused(error.error_code, "The SDK refused a script declaration.")
    return Script(text=source.body.decode(), check_code="CODEGEN_LINE_CHECKED", model_version=model.version,
                  configuration=model._configuration())


def check_study_lines(version: str, name: str, values: Mapping[str, Any], form: Form, *,
                      stages: tuple[str, ...], case_dir: Path) -> Script:
    """Check the study's declarations using the registered calibration model."""
    values = {key: value for key, value in values.items() if key != "run"}
    form = replace(form, verdicts={key: value for key, value in form.verdicts.items() if key != "run"},
                   choices={key: value for key, value in form.choices.items() if key != "run"})
    draft = check_lines("calibrate", values, form, case_dir=case_dir)
    if draft.refusal:
        return draft
    config = draft.configuration
    values = dict(config["inputs"])
    if config["keywords"]:
        values["keywords"] = config["keywords"]
    try:
        text = "\n".join([
            "# %% Study", *_CASE_HEADER,
            f"base = c.version({version!r}).model",
            f"s = c.study(base, name={name!r},",
            *(f"    {key}={_literal(value)}," for key, value in sorted(values.items())),
            ")", "",
            'if __name__ == "__main__":',
            *(f"    s.{stage}()" for stage in stages), "",
        ])
    except DeclarationError as refused:
        return _refused(refused.error_code, "The SDK refused a study declaration.")
    return replace(draft, text=text)


def _script_name(template: str) -> str:
    """The script a reviewed run of ``template`` publishes: a bare study has its own, everything else ``case.py``."""
    return {"optimize": "optimize.py", "tradeoff": "tradeoff.py", "assimilate": "assimilate.py"}.get(
        template, "case.py")


def _refused(code: str, reason: str) -> Script:
    return Script(refusal=(code, reason))


def _check(source: Source) -> tuple[str | None, tuple[str, str] | None]:
    from trid3nt.workspace.case import _pinned_rows, _template_hashes
    from trid3nt.workspace.link_lock import kept_files
    from trid3nt.workspace.lock import Lock

    root = source.path.parent
    lock = Lock(root)
    paths = {"trid3nt.lock", *(f"data/{sha}.py" for sha in _template_hashes(lock.data)), *kept_files(lock.data)}
    for entry in _pinned_rows(lock.data):
        paths.update((lock.relative(entry["uri"]), *(entry.get("files") or {})))
    with TemporaryDirectory(dir=root, prefix=".script-check-") as staging:
        snapshot = Path(staging)
        for relative in paths:
            origin = lock.local(relative)
            target = snapshot / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin, target)
        _hold_runs(root, snapshot)
        path = snapshot / source.path.name
        path.write_bytes(source.body)
        return _standalone(path)


def _hold_runs(root: Path, snapshot: Path) -> None:
    """The snapshot reads the case's own finished runs as the case does: its journal, each journalled run's staged
    deck and the meshes the case keeps, linked (copied across devices), never written through."""
    from trid3nt.store.journal import read_records

    journal = root / "runs" / "run_journal.jsonl"
    if not journal.is_file():
        return
    (snapshot / "runs").mkdir(exist_ok=True)
    shutil.copyfile(journal, snapshot / "runs" / journal.name)
    held = {Path("cache") / "mesh"}
    held.update(Path("cache") / str(record["engine"]) / str(record["run_id"])
                for record in read_records(journal) if record.get("engine") and record.get("run_id"))
    for relative in held:
        if (root / relative).is_dir():
            (snapshot / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(root / relative, snapshot / relative, copy_function=_link)


def _link(origin: str, target: str) -> None:
    try:
        os.link(origin, target)
    except OSError:
        shutil.copy2(origin, target)


def _standalone(path: Path) -> tuple[str | None, tuple[str, str] | None]:
    from trid3nt.settings import run_stated

    done = subprocess.run([sys.executable, "-c", _VERIFY, str(path)],
                          cwd=path.parent, input=json.dumps(run_stated()), capture_output=True, text=True, check=False)
    if not done.returncode and done.stdout.strip():
        try:
            digest, refusal = json.loads(done.stdout.splitlines()[-1])
            return digest, tuple(refusal) if refusal else None
        except (ValueError, TypeError):
            pass
    sentence = "The script's standalone plan refused."
    if done.stderr.strip():
        sentence += "\n" + done.stderr.strip()
    return None, ("CODEGEN_CHECK_FAILED", sentence)


def _render(template: str, model: Model, values: Mapping[str, Any], form: Form) -> str:
    lines = ["# %% Case", *_CASE_HEADER]
    lines.append(f"m = c.model({template!r})")
    inputs = dict(values)
    controls = {name: inputs.pop(name) for name in ("until_step", "until_time", "time_limit") if name in inputs}
    initial = inputs.pop("initial_state", None)
    keywords = inputs.pop("keywords", {}) or {}
    picks = inputs.pop("picks", {}) or {}
    if not isinstance(keywords, Mapping):
        raise DeclarationError("The keywords declaration takes a mapping.", error_code="KEYWORD_REFUSED")
    if not isinstance(picks, Mapping):
        raise DeclarationError("The picks declaration takes a mapping.")
    inputs.update({name: {"source": source} for name, source in picks.items()})
    inputs.update(keywords)

    strict = inputs.pop("strict", None)
    if strict is not None and strict is not True:
        raise DeclarationError("Generation requires a strict fill.", error_code="CODEGEN_STRICT_REQUIRED")
    time = form.verdicts.get("event_time")
    if time is not None and isinstance(inputs.get("event_time"), str) and inputs["event_time"].lower() == "now":
        inputs["event_time"] = time.value
    for name, verdict in form.verdicts.items():
        if getattr(verdict.origin, "value", None) == "user" and verdict.value is not None:
            inputs.setdefault(name, verdict.value)
        elif verdict.state == "accepted" and verdict.value is None:
            try:
                row = model._workflow.input(name)
            except Exception:
                continue
            if getattr(row, "empty_allowed", False):
                inputs.setdefault(name, None)

    lines.extend(("", "# %% Inputs"))
    names = list(dict.fromkeys((*inputs, *form.choices)))
    groups = (("domain",), ("bed", "rivers", "streams", "waterbodies", "river_areas", "landcover"),
              ("soil", "thickness", "conductivity", "water_table"), ("rain", "recharge", "level", "weather"))
    grouped = [[name for name in group if name in names] for group in groups]
    grouped.append([name for name in names if not any(name in group for group in groups)])
    for group in (group for group in grouped if group):
        if lines[-1] != "# %% Inputs":
            lines.append("")
        width = max(len(_target(name)) for name in group)
        for name in group:
            rows = _input_lines(model, name, inputs, form)
            target = _target(name)
            if rows and rows[0].startswith(target + " = "):
                rows[0] = target.ljust(width) + rows[0][len(target):]
            lines.extend(rows)
    if initial is not None:
        if not initial.run_id:
            raise DeclarationError("initial_state needs its source run id for replay.", error_code="RUN_STATE_INVALID")
        lines.extend(("", f"m.initial_state = c.runs[{initial.run_id!r}].state()"))
    args = ", ".join(f"{name}={_literal(value)}" for name, value in controls.items())
    return "\n".join([*lines, _RUN.replace("m.run()", f"m.run({args})")])


def _input_lines(model: Model, name: str, inputs: Mapping[str, Any], form: Form) -> list[str]:
    choices = form.choices.get(name, ())
    if not choices:
        return [_set(model, name, inputs[name])]
    return _source_lines(model, name, inputs.get(name), choices)


def _source_lines(model: Model, name: str, value: Any, choices: tuple[SourceRequest, ...]) -> list[str]:
    if any("source" in choice.options for choice in choices):
        raise DeclarationError("The request uses the reserved source selector as an option.",
                               error_code="CODEGEN_SOURCE_OPTION_CONFLICT")
    asks = [{"source": choice.source, **choice.options} for choice in choices]
    reasons = [f"  # ranked {choice.rank} of {choice.candidate_count}" for choice in choices]
    if len(asks) == 1 and not isinstance(value, (tuple, list)):
        return [_set(model, name, asks[0]) + reasons[0]]
    rows = list(zip(asks, reasons, strict=True))
    if isinstance(value, (tuple, list)):
        named_count = sum(isinstance(item, Mapping) and "source" in item for item in value)
        if named_count != len(rows):
            raise DeclarationError("The recorded choices do not cover all named surfaces.",
                                   error_code="CODEGEN_SOURCE_TRACE_INCOMPLETE")
        traced = iter(rows)
        rows = [next(traced) if isinstance(item, Mapping) and "source" in item else (item, "") for item in value]
    model[name] = [item for item, _ in rows]
    return [f"{_target(name)} = [", *(f"    {_literal(item)},{reason}" for item, reason in rows), "]"]


def _target(name: str) -> str:
    if name.isidentifier() and not name.startswith("_") and not keyword.iskeyword(name):
        return f"m.{name}"
    return f"m[{name!r}]"


def _set(model: Model, name: str, value: Any) -> str:
    model[name] = value
    if getattr(model._workflow.template, "INTERFACE", None) is not None and ":" in name:
        module, _, _ = name.partition(":")
        key, _ = model._held(name)
        identifier = key.partition(":")[2].strip()
        if module.strip().lower() in model._workflow.bodies() and identifier.isidentifier():
            return f"m.{module.strip().lower()}.{identifier} = {_literal(value)}"
    return f"{_target(name)} = {_literal(value)}"


def _literal(value: Any) -> str:
    from trid3nt.inputs.rain import DesignStorm, Rain
    from trid3nt.inputs.aquifer import _Measure
    from trid3nt.inputs.temporal import Series

    if isinstance(value, _Measure):
        return f"trid3nt.inputs.{type(value).__name__}({_literal(value.value)})"
    if isinstance(value, DesignStorm):
        return f"trid3nt.inputs.DesignStorm(mm_per_day={_literal(value.mm_per_day)}, hours={_literal(value.hours)})"
    if isinstance(value, Rain):
        return f"trid3nt.inputs.Rain({_literal(value.series)}, {_literal(value.interval_s)})"
    if isinstance(value, Series):
        return (f"trid3nt.inputs.Series({_literal(list(value.times_s))}, {_literal(list(value.values))}, "
                f"units={_literal(value.units)})")
    if value is Ellipsis:
        return "..."
    if value is None or type(value) in (bool, int, str) or (type(value) is float and math.isfinite(value)):
        return repr(value)
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{_literal(key)}: {_literal(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(_literal, value)) + "]"
    if isinstance(value, tuple):
        return "(" + ", ".join(map(_literal, value)) + ("," if len(value) == 1 else "") + ")"
    raise DeclarationError("A value has no supported Python literal.", error_code="CODEGEN_LITERAL_UNSUPPORTED")
