"""The pick editor: a batch of decisions written into case.py, then one plan.

A decision names a search of the bound case (``q<n>``, else the last of its kind) and the row it chose, and carries
only decisions and typed values - never code. Each kind is the smallest edit of case.py through ``Source``, written
as the plan's expansion writes it, so the plan makes no edit to the line: a source is
``on = find(query, ...).fetch('<name>', <open parameter>=...)``, a template ``m = c.model('<name>')`` with each
required input left open as ``...``, an algorithm ``on = on.pipe(<entry>, <open argument>=..., ...)`` (a routine by
its imported alias). Each carries its rank comment: the row's name, never its rank, so a later ranking cannot change
it. A setting is a key of the run call's ``settings=`` and a keyword one assignment line. The plan returns the
checklist of what is still open.
"""

from __future__ import annotations

import ast
import json
import logging
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from trid3nt.errors import DeclarationError
from .source import Source, _bytes, _first_line, _insertion, _model_conflict

__all__ = ["Picked", "pick"]

logger = logging.getLogger(__name__)

_FIELDS = frozenset({"search", "kind", "k", "name", "on", "values", "provenance"})
_PROVENANCE = frozenset({"stated", "derived", "template"})


@dataclass(frozen=True)
class Picked:
    """What a batch did: the text the caller reads (the plan's form, its checklist included), the case.py diff, and
    the plan's result - ``None`` where the plan could not run and case.py keeps the picks."""

    text: str
    diff: str
    result: Any = None


@dataclass(frozen=True)
class _Step:
    kind: str
    row: dict[str, Any]
    query: str
    context: Mapping[str, Any]
    on: str
    values: Mapping[str, Any]
    count: int = 0


def _refuse(sentence: str, code: str) -> DeclarationError:
    return DeclarationError(sentence, error_code=code)


def _options(rows: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(f"{row['k']}. {row['name']}" for row in rows) or "no rows"


def _bound() -> Any:
    from trid3nt.workspace.case import _BOUND

    if (held := _BOUND.get()) is None:
        raise _refuse("A pick edits the bound case's case.py: call it inside `with case.bound():`.", "PICK_UNBOUND")
    return held[0]


def _decided(case: Any, decision: Any) -> _Step:
    """One decision checked against the case's searches -> its step; a bad one refuses before anything is edited."""
    if not isinstance(decision, Mapping) or not decision.keys() <= _FIELDS:
        raise _refuse(f"A decision carries only {', '.join(sorted(_FIELDS))}.", "PICK_FIELD")
    handle, kind = decision.get("search"), decision.get("kind")
    if handle is not None:
        found = case.searches.get(handle)
        if found is None:
            raise _refuse(f"No search {handle!r} in this case; it holds {', '.join(case.searches) or 'none'}.",
                          "PICK_SEARCH")
    else:
        held = [found for found in case.searches.values() if kind in (None, found.kind)]
        if not held:
            raise _refuse(f"Search {kind or 'first'} before picking.", "PICK_SEARCH")
        found = held[-1]
    if kind not in (None, found.kind):
        raise _refuse(f"{found.handle} is a {found.kind} search, not {kind}.", "PICK_SEARCH")
    rank, name = decision.get("k"), decision.get("name")
    if (rank is None) == (name is None):
        raise _refuse("Name the row by its k or by its name, not both.", "PICK_RANK")
    if rank is not None:
        if type(rank) is not int or not 1 <= rank <= len(found):
            raise _refuse(f"{found.handle} has no row {rank!r}: {_options(found)}.", "PICK_RANK")
        row = found[rank - 1]
    else:
        row = next((row for row in found if str(row["name"]).upper() == str(name).upper()), None)
        if row is None:
            raise _refuse(f"{found.handle} has no row named {name!r}: {_options(found)}.", "PICK_NAME")
    values = decision.get("values", {})
    if not isinstance(values, Mapping) or not all(isinstance(key, str) for key in values):
        raise _refuse("values is a mapping of names to typed values.", "PICK_VALUES")
    provenance = decision.get("provenance", {})
    if not isinstance(provenance, Mapping) or not set(provenance.values()) <= _PROVENANCE:
        raise _refuse(f"provenance gives each value one of {', '.join(sorted(_PROVENANCE))}.", "PICK_VALUES")
    on = decision.get("on", "")
    if found.kind in ("source", "algorithms") and not (
            isinstance(on, str) and (on.isidentifier() or on.startswith("m.") and on[2:].isidentifier())):
        raise _refuse("State on: the case.py variable, or m.<slot>, the pick assigns or pipes.", "PICK_ON")
    if found.kind == "settings":
        from trid3nt.settings import entry, refuse_person_only, typed

        if set(values) != {"value"}:
            raise _refuse("A setting pick states its value: values {\"value\": ...}.", "PICK_VALUES")
        slot = entry(row["name"])
        refuse_person_only(slot.identifier)
        values = {slot.identifier: typed(slot, values["value"])}
    if found.kind == "keywords" and not set(values) <= {"value"}:
        raise _refuse("A keyword pick states at most values {\"value\": ...}.", "PICK_VALUES")
    return _Step(found.kind, dict(row), found.query, found.context, on, dict(values), len(found))


def _variables(source: Source) -> dict[str, ast.expr]:
    """The value of each plain variable the script assigns at its top level, the last assignment of a name."""
    return {item.targets[0].id: item.value for item in source.statements()
            if isinstance(item, ast.Assign) and len(item.targets) == 1 and isinstance(item.targets[0], ast.Name)}


def _held(source: Source, on: str) -> ast.expr | None:
    """The value ``on`` holds in case.py: a variable, else the slot ``m.<on>`` states."""
    if on.startswith("m."):
        return source.assignments().get(on[2:])
    return _variables(source).get(on) or source.assignments().get(on)


def _call(arguments: str, values: Mapping[str, Any]) -> str:
    """The entry's rendered arguments followed by the values the decision states."""
    from .codegen import _literal

    return ", ".join([arguments, *(f"{name}={_literal(value)}" for name, value in values.items())])


def _source_gaps(step: _Step) -> tuple[str, ...]:
    """The required parameters a source takes that nothing in the search or the decision answers - what the plan's
    source choice writes as ``...``. A parameter that only the model's own place answers is left to the plan."""
    from trid3nt.runtime.match import Need, needed, sources_with_coverage
    from .search import _place_sync

    coverage = step.row.get("coverage") or {}
    data_class = coverage.get("data_class") or step.context.get("class")
    rows = [row for name, row in sources_with_coverage() if name == step.row["name"]
            and data_class in (None, row.data_class) and coverage.get("kind") in (None, row.kind)]
    if not rows:
        return ()
    _, lon, lat = _place_sync(step.context.get("place"))
    need = Need(slot=rows[0].data_class, data_class=rows[0].data_class, lon=lon, lat=lat)
    return tuple(gap for gap in sorted(needed(step.row["name"], rows[0], need))
                 if gap not in step.values and (lon is not None or gap != "seed_point"))


def _rank(step: _Step) -> str:
    return f"rank {step.row['k']} of {step.count}: {_first_sentence(step.row.get('what', ''))}".rstrip(": ")


def _first_sentence(text: str) -> str:
    return str(text).strip().partition("\n")[0]


def _find_imported(source: Source) -> bool:
    return any((binding.asname or binding.name.partition(".")[0]) == "find"
               for item in source.tree().body if isinstance(item, (ast.Import, ast.ImportFrom))
               for binding in item.names)


def _source(source: Source, step: _Step) -> None:
    from .codegen import _literal, _target as slot_target

    if not _find_imported(source):
        source.replace([(_insertion(_first_line(source.tree()), 0), "from trid3nt import find\n")])
    asked = step.context.get("class") or step.query
    scope = "".join(f", {key}={_literal(step.context[key])}" for key in ("place", "window") if key in step.context)
    arguments, _ = source.link_arguments("fetch", step.row["name"], _source_gaps(step), ())
    expression = f"find({asked!r}{scope}).fetch({_call(arguments, step.values)})"
    held = _held(source, step.on)
    if held is not None:
        source.replace([(held, expression), source.note(held, _rank(step))])
    else:
        source.insert([f"{slot_target(step.on[2:]) if step.on.startswith('m.') else step.on} = {expression}  # {_rank(step)}"])


def _template(source: Source, step: _Step) -> None:
    from .codegen import _RUN

    line = f"c.model({step.row['name']!r})"
    stated = next((item for item in source.statements()
                   if isinstance(item, ast.Assign) and len(item.targets) == 1
                   and isinstance(item.targets[0], ast.Name) and item.targets[0].id == "m"), None)
    if stated is None:
        source.insert([f"m = {line}  # {_rank(step)}"])
        if not _run_calls(source):
            source.body += _RUN.encode()
    elif (isinstance(stated.value, ast.Call) and isinstance(stated.value.func, ast.Attribute)
          and stated.value.func.attr == "pick" and isinstance(stated.value.func.value, ast.Call)):
        source.replace([(stated.value, line), source.note(stated.value, _rank(step))])
    else:
        _model_conflict()
    model = source.model(step.row["name"])
    held = source.assignments()
    source.insert([f"m.{row.name} = ..." for row in model._workflow.inputs
                   if row.required and row.name not in model._stated and row.name not in model._keywords
                   and row.name not in held and row.name not in step.values])
    if step.values:
        source.revise(model, step.values)


def _algorithm(source: Source, step: _Step) -> None:
    if step.row.get("mesh_operation"):
        if step.on != "m.mesh":
            raise _refuse("A mesh operation is applied on m.mesh.", "PICK_ON")
        from dataclasses import replace
        from .expansion import mesh_expression

        model = source.model()
        chain = model.mesh.pipe(step.row["name"], **step.values)
        choices = tuple(item for item in chain.op_choices if item[0] != step.row["name"])
        chain = replace(chain, op_choices=(*choices, (step.row["name"], step.row["k"], step.count,
                                                     step.row.get("what", ""))))
        if "mesh" in source.assignments():
            source.fold_mesh(chain)
        else:
            source.insert(["m.mesh = " + mesh_expression(chain.name, chain.recipe, op_choices=chain.op_choices)])
        return
    from trid3nt.runtime.chains import operation_gaps
    from .inventory import inventory
    from .selection import operation_settings

    if _held(source, step.on) is None:
        raise _refuse(f"case.py assigns nothing to {step.on}: pick a source for it first.", "PICK_ON")
    name = step.row["name"]
    entry = next(node for node in inventory("routine", "qgis") if node.id == name)
    arguments, imports = source.link_arguments("pipe", name, operation_gaps(entry, step.values),
                                               operation_settings(name, step.values))
    if imports:
        source.replace(imports)
    held = _held(source, step.on)
    call = f".pipe({_call(arguments, step.values)})"
    if step.on.startswith("m.") or step.on not in _variables(source):
        text = ast.get_source_segment(source.body.decode(), held)
        source.replace([(held, (text if isinstance(held, (ast.Call, ast.Name, ast.Attribute)) else f"({text})") + call),
                        source.note(held, _rank(step))])
        return
    last = next(item for item in reversed(source.statements())
                if isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name) and item.targets[0].id == step.on)
    lines = source.body.splitlines()
    source.replace([(_insertion(last.end_lineno, len(lines[last.end_lineno - 1])),
                     f"\n{step.on} = {step.on}{call}  # {_rank(step)}")])


def _run_calls(source: Source) -> list[ast.Call]:
    return [node for node in ast.walk(source.tree()) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and node.func.attr == "run"
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "m"]


def _setting(source: Source, step: _Step) -> None:
    from .codegen import _literal

    runs = _run_calls(source)
    if len(runs) != 1:
        raise _refuse("State one m.run(...) call in case.py for the setting to ride on.", "PICK_RUN")
    call = runs[0]
    held = next((keyword for keyword in call.keywords if keyword.arg == "settings"), None)
    if held is None:
        end = _insertion(call.end_lineno, call.end_col_offset - 1)
        source.replace([(end, (", " if call.args or call.keywords else "") + f"settings={_literal(dict(step.values))}")])
        return
    try:
        stated = ast.literal_eval(held.value)
    except ValueError:
        raise _refuse("case.py states settings= as more than a literal mapping; edit it there.",
                      "PICK_RUN") from None
    source.replace([(held.value, _literal({**stated, **step.values}))])


def _keyword(source: Source, step: _Step) -> None:
    source.revise(source.model(), {step.row["name"]: step.values.get("value", Ellipsis)})


_APPLY = {"source": _source, "templates": _template, "algorithms": _algorithm, "settings": _setting,
          "keywords": _keyword}


def _plan_settings(source: Source) -> dict[str, Any] | None:
    held = next((keyword for call in _run_calls(source) for keyword in call.keywords if keyword.arg == "settings"), None)
    return None if held is None else ast.literal_eval(held.value)


def pick(decisions: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> Picked:
    """Apply a turn's decisions to the bound case's case.py in order, then plan once -> what the caller reads.

    Each decision is ``{search: "q<n>", k: <row> | name: <row name>, on: <variable or m.slot>, values: {...},
    provenance: {...}}``; a single decision is a list of one. A template pick is applied first, since the slots
    the others state exist only after it; its values state the template's inputs and keywords. A decision the case's searches cannot bear (an unknown handle, a row out
    of range, a name no row holds, a person-only setting) refuses the whole batch with the options, and case.py is
    written only when every edit has applied. A value a decision leaves out becomes ``...`` in case.py, which the plan
    lists as needing a value. The plan's failure leaves case.py as picked and says so."""
    from trid3nt.workspace.runner import blocking

    case = _bound()
    batch = [decisions] if isinstance(decisions, Mapping) else list(decisions)
    if not batch:
        raise _refuse("A pick batch holds at least one decision.", "PICK_EMPTY")
    logger.info("pick %s decisions: %s", case.name, json.dumps(batch, default=str, sort_keys=True))
    steps = sorted((_decided(case, decision) for decision in batch), key=lambda step: step.kind != "templates")
    path = case.root / "case.py"
    before = _bytes(path)
    if before is None:
        from .codegen import blank_script

        source = blank_script(path)
    else:
        source = Source(path, before, before)
    for step in steps:
        _APPLY[step.kind](source, step)
    source.write()
    written = _bytes(path)
    planned = Source(path, written, written)
    result, failure = None, None
    try:
        settings = _plan_settings(planned)

        async def plan() -> Any:
            return await planned.model()._run(plan=True, settings=settings, source=planned)

        result = blocking(plan)
    except Exception as error:  # noqa: BLE001 - case.py is the person's Python; any failure of it is the plan's answer
        failure = (getattr(error, "error_code", type(error).__name__), str(error))
    if result is not None and result.code and not result.form.checklist and result.form.refusal is not None:
        failure, result = (result.code, result.sentence or ""), None
    shown = Source(path, before or b"", before or b"")
    shown.body = _bytes(path) or b""
    text = (repr(result.form) if failure is None
            else f"plan failed {failure[0]}: {failure[1]}\ncase.py keeps the picks.")
    logger.info("pick %s diff:\n%s", case.name, shown.diff)
    logger.info("pick %s returned:\n%s", case.name, text)
    return Picked(text, shown.diff, result)
