"""Edit and publish the direct declaration spans of a Python case script."""

from __future__ import annotations

import ast
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from trid3nt.errors import DeclarationError

if TYPE_CHECKING:
    from trid3nt.assist.selection import Candidate, ExpandLink, Choice
    from trid3nt.inputs.chain import Site
    from trid3nt.inputs.coverage import CoverageRepair, Shortfall
    from trid3nt.workspace.model import Model


class Source:
    """Edit direct declarations in a case script and hold the bytes for review."""

    def __init__(self, path: Path, original: bytes | None, recipe: bytes) -> None:
        self.path = path
        self.original = original
        self.recipe = recipe
        self.body = recipe if original is None else original

    @property
    def diff(self) -> str:
        before = self.recipe if self.original is None else self.original
        return "".join(unified_diff(before.decode().splitlines(keepends=True),
                                    self.body.decode().splitlines(keepends=True),
                                    fromfile="recipe" if self.original is None else self.path.name,
                                    tofile=self.path.name))

    def assignments(self) -> dict[str, ast.expr]:
        return {name: value for stmt in self.statements()
                if (item := _assignment(stmt)) is not None for name, value in (item,)}

    def statements(self) -> list[ast.stmt]:
        return list(self.tree().body)

    def tree(self) -> ast.Module:
        try:
            return ast.parse(self.body)
        except SyntaxError as error:
            raise DeclarationError(f"case.py:{error.lineno}:{error.offset}: correct the Python syntax.",
                                   error_code="CASE_SCRIPT_SYNTAX") from error

    def fold_mesh(self, chain: Any) -> None:
        """Fold direct mesh assignments into the first declaration."""
        from .expansion import mesh_expression

        statements = [stmt for stmt in self.statements()
                      if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                      and isinstance(stmt.targets[0], ast.Attribute)
                      and isinstance(stmt.targets[0].value, ast.Name)
                      and stmt.targets[0].value.id == "m" and stmt.targets[0].attr == "mesh"]
        if not statements:
            return
        rendered = mesh_expression(chain.name, chain.recipe, rank=chain.rank, count=chain.count,
                                   summary=chain.summary, op_choices=chain.op_choices)
        first_line = self.body.splitlines()[statements[0].lineno - 1].decode()
        if not chain.rank and "  # rank " in first_line:
            head, tail = rendered.split("\n", 1)
            rendered = head + first_line[first_line.index("  # rank "):] + "\n" + tail
        import re

        old = "\n".join(line.decode() for line in self.body.splitlines()[statements[0].lineno - 1:statements[0].end_lineno])
        comments = dict(re.findall(r"\.pipe\(['\"]([^'\"]+)['\"][^\n]*?\s+(# rank [^\n]+)", old))
        lines = rendered.splitlines()
        for i, line in enumerate(lines):
            match = re.search(r"\.pipe\(['\"]([^'\"]+)", line)
            if match and match.group(1) in comments and "  # rank " not in line:
                lines[i] += "  " + comments[match.group(1)]
        rendered = "\n".join(lines)
        edits = [(statements[0], "m.mesh = " + rendered)]
        edits.extend((stmt, "") for stmt in statements[1:])
        self.replace(edits)

    def revise(self, model: Model, values: Mapping[str, Any]) -> None:
        from .codegen import _set

        assigned = self.assignments()
        edits, new = [], []
        for name, value in values.items():
            line = _set(model, name, value)
            target, expr = _assignment(ast.parse(line).body[0])
            if target in assigned:
                edits.append((assigned[target], ast.unparse(expr)))
            elif name in assigned:
                edits.append((assigned[name], ast.unparse(expr)))
            else:
                new.append(line)
        self.replace(edits)
        self.insert(new)

    def insert(self, new: list[str]) -> None:
        """Add lines before the script's run: its ``__main__`` guard or its own top-level ``m.run`` statement,
        else at the end."""
        if new:
            main = next((stmt for stmt in self.tree().body
                         if (isinstance(stmt, ast.If) and ast.unparse(stmt.test) == "__name__ == '__main__'")
                         or _model_run(stmt)), None)
            lines = self.body.splitlines(keepends=True)
            index = len(lines) if main is None else main.lineno - 1
            lines[index:index] = [("\n" + "\n".join(new) + "\n").encode()]
            self.body = b"".join(lines)

    def owner(self) -> str | None:
        for constructor in self.constructors():
            path = constructor.args[0] if constructor.args else next(
                (kw.value for kw in constructor.keywords if kw.arg == "path"), None)
            if isinstance(path, ast.Constant) and isinstance(path.value, str) and path.value.isidentifier():
                return path.value
        return None

    def constructors(self) -> list[ast.Call]:
        declared = []
        for statement in self.statements():
            if (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                    and isinstance(target := statement.targets[0], ast.Name) and target.id == "m"
                    and isinstance(value := statement.value, ast.Call) and isinstance(fn := value.func, ast.Attribute)
                    and fn.attr == "model" and isinstance(fn.value, ast.Name) and fn.value.id == "c"):
                declared.append(value)
        return declared

    def overlay(self, generated: Source) -> None:
        assigned = self.assignments()
        text = generated.body.decode()
        lines = generated.body.splitlines()
        edits, new = [], []
        for stmt in generated.statements():
            declaration = _assignment(stmt)
            if declaration is None:
                continue
            name, value = declaration
            suffix = lines[stmt.end_lineno - 1][stmt.end_col_offset:].decode()
            comment = suffix if suffix.lstrip().startswith("#") else ""
            if name in assigned:
                edits.append((assigned[name], ast.get_source_segment(text, value) + comment))
            else:
                new.append(ast.get_source_segment(text, stmt) + comment)
        self.replace(edits)
        self.insert(new)

    def replace(self, edits: list[tuple[ast.expr, str]]) -> None:
        offsets = [0]
        for line in self.body.splitlines(keepends=True):
            offsets.append(offsets[-1] + len(line))
        changes: dict[tuple[int, int], bytes] = {}
        for node, text in edits:
            span = (offsets[node.lineno - 1] + node.col_offset,
                    offsets[node.end_lineno - 1] + node.end_col_offset)
            patch = text.encode()
            if changes.setdefault(span, patch) != patch:
                _edit_conflict(node.lineno)
        end_of_previous = 0
        ordered = sorted(changes.items())
        for (start, end), _ in ordered:
            if start < end_of_previous:
                _edit_conflict(self.body.count(b"\n", 0, start) + 1)
            end_of_previous = end
        for (start, end), patch in reversed(ordered):
            self.body = self.body[:start] + patch + self.body[end:]

    def write(self, *, lock_revision: bytes | None = None) -> None:
        from trid3nt.workspace.lock import _held

        with _held(self.path.parent):
            if _bytes(self.path) != self.original:
                raise DeclarationError("case.py changed during fill.", error_code="CASE_SCRIPT_CHANGED")
            if lock_revision is not None and _bytes(self.path.parent / "trid3nt.lock") != lock_revision:
                raise DeclarationError("The case inputs changed during coverage review.",
                                       error_code="CASE_REVIEW_STALE")
            if self.body != self.original:
                _write(self.path, self.body)

    def expand_template(self, selection: Choice, entry: Candidate, rank: int, count: int, query: str) -> None:
        if Path(selection.site[0]).resolve() != self.path or len(selection.site) != 5:
            raise DeclarationError("Choose the template directly in case.py.", error_code="CASE_CHOICE_SPAN")
        if selection.revision != sha256(self.body).hexdigest():
            raise DeclarationError("case.py changed before template selection.", error_code="CASE_SCRIPT_CHANGED")
        call = _call_on(self, selection.site, "pick")
        if call is None or not isinstance(call.func.value, ast.Call):
            raise DeclarationError("State the model choice directly.", error_code="CASE_CHOICE_SPAN")
        model = call.func.value
        if not isinstance(model.func, ast.Attribute) or model.func.attr != "model":
            raise DeclarationError("State the model choice directly.", error_code="CASE_CHOICE_SPAN")
        if not model.args:
            raise DeclarationError("State the model query directly.", error_code="CASE_CHOICE_SPAN")
        suffix = _insertion(model.end_lineno, model.end_col_offset)
        suffix.end_lineno, suffix.end_col_offset = call.end_lineno, call.end_col_offset
        lines = self.body.splitlines()
        comment = _insertion(call.end_lineno, len(lines[call.end_lineno - 1]))
        self.replace([(model.args[0], repr(entry.name)), (suffix, ""),
                      (comment, f"  # rank {rank} of {count} for {query!r}: {entry.summary}")])

    def note(self, node: ast.expr, text: str) -> tuple[ast.expr, str]:
        """The edit that leaves ``text`` as the one trailing comment of the line ``node`` ends on."""
        line = self.body.splitlines()[node.end_lineno - 1]
        suffix = line[node.end_col_offset:]
        if suffix.strip().startswith(b"#"):
            span = _insertion(node.end_lineno, node.end_col_offset)
            span.end_col_offset = len(line)
            return span, f"  # {text}"
        return _insertion(node.end_lineno, len(line)), f"  # {text}"

    def expand_link(self, edit: ExpandLink) -> None:
        link = edit.node
        if link.action.revision != sha256(self.body).hexdigest():
            raise DeclarationError("case.py changed before link selection.", error_code="CASE_SCRIPT_CHANGED")
        call = _call_on(self, link.site, link.kind) or _call_on(self, link.site, "pick")
        if (call is None or len(link.action.site) != 5
                or Path(link.action.site[0]).resolve() != self.path):
            raise DeclarationError("The link choice no longer matches its direct case.py argument.",
                                   error_code="CASE_CHOICE_SPAN")
        separator = ""
        argument = call.args[0] if call.args else None
        if argument is None or not isinstance(argument, ast.Constant) or argument.value != link.action.argument:
            raise DeclarationError("The link choice no longer matches its case.py argument.",
                                   error_code="CASE_CHOICE_SPAN")
        arguments, imports = self.link_arguments(link.kind, edit.entry.name, edit.gaps, edit.settings)
        lines = self.body.splitlines()
        comment = _insertion(call.end_lineno, len(lines[call.end_lineno - 1]))
        noted = bool(link.action.name) and lines[call.end_lineno - 1][call.end_col_offset:].strip().startswith(b"#")
        changes = [*imports, (argument, arguments + separator),
                   *(() if noted else ((comment, f"  # rank {edit.rank} of {edit.count}: {edit.entry.summary}"),))]
        if call.func.attr == "pick":
            method = _insertion(call.func.end_lineno, call.func.end_col_offset - len("pick"))
            method.end_col_offset += len("pick")
            changes.append((method, link.kind))
        if link.kind == "pipe" and isinstance(call.func.value, ast.Call):
            operation = call.func.value
            if isinstance(operation.func, ast.Attribute) and operation.func.attr == "find":
                changes.append((operation, ast.get_source_segment(self.body.decode(), operation.func.value)))
        self.replace(changes)

    def link_arguments(self, kind: str, name: str, gaps: Sequence[str],
                       settings: Sequence[tuple[str, str, object]]) -> tuple[str, list[tuple[ast.expr, str]]]:
        """The text a chosen entry takes in its call - the entry (a routine by its imported alias), each open
        argument as ``...``, each approved setting with its source - and the imports that text needs."""
        from trid3nt.entries import CATALOGS

        action, imports = repr(name), []
        if kind == "pipe" and name in CATALOGS["routine"]:
            action, imports = self._operation_import(name)
        arguments = ", ".join([action, *(f"{gap}=..." for gap in gaps)])
        if settings:
            rendered = [f"    {arg}={value!r}{',' if i < len(settings) - 1 else ''}"
                        f"  # from settings: {key}" for i, (arg, key, value) in enumerate(settings)]
            arguments += ",\n" + "\n".join(rendered) + "\n    "
        return arguments, imports

    def _operation_import(self, name: str) -> tuple[str, list[tuple[ast.expr, str]]]:
        from trid3nt.entries import CATALOGS

        return self._binding(CATALOGS["routine"][name].fn, name)

    def declare_fetch(self, name: str, data_class: str, request: Any) -> None:
        from trid3nt import find
        from .codegen import _literal, _target

        alias, imports = self._binding(find, "find")
        supplied = [repr(request.source), *(f"{arg}={_literal(value)}" for arg, value in request.options.items())]
        expression = f"{alias}({data_class!r}).fetch({', '.join(supplied)})"
        target = self.assignments().get(name)
        if target is None:
            self.replace(imports)
            self.insert([f"{_target(name)} = {expression}"])
        else:
            self.replace([*imports, (target, expression)])

    def apply_coverage(self, model: Model, short: Shortfall, repair: CoverageRepair,
                       rank: int, count: int) -> None:
        from trid3nt import find
        from trid3nt.inputs.coverage import ACCEPT, MERGE, acknowledge_coverage
        from .codegen import _literal

        scope = short.scope
        target = self.assignments().get(scope.slot) if scope is not None else None
        if target is None or scope.slot not in model._chains:
            raise DeclarationError("Assign the reviewed bed link directly in case.py.",
                                   error_code="CASE_CHOICE_SPAN")
        if repair.operation == ACCEPT:
            alias, imports = self._binding(acknowledge_coverage, acknowledge_coverage.__name__)
            args = [f"code={short.code!r}", f"revision={scope.revision!r}"]
        else:
            alias, imports = self._operation_import(repair.operation)
            if repair.operation == "to_datum":
                args = [f"target={scope.frame!r}"]
                if repair.at is not None:
                    args.append(f"at={_literal(repair.at)}")
            else:
                args = [f"region={_literal(scope.region)}"] if repair.operation not in ("grid_soundings", "to_elevation") else []
            if repair.operation == MERGE:
                find_alias, find_import = self._binding(find, "find")
                # Both imports may start at the first executable line.
                if imports and find_import and _span(imports[0][0]) == _span(find_import[0][0]):
                    imports = [(imports[0][0], imports[0][1] + find_import[0][1])]
                else:
                    imports.extend(find_import)
                head = model._chains[scope.slot].head.options
                search = ", ".join(f"{name}={_literal(value)}" for name, value in head.items())
                fetch = ", ".join([repr(repair.source), *(f"{name}=..." for name in repair.gaps)])
                args.insert(0, f"other={find_alias}({search}).fetch({fetch})")
                if scope.frame is not None:
                    args.append(f"frame={scope.frame!r}")
        declaration = ast.get_source_segment(self.body.decode(), target)
        call = f"({declaration}).pipe({', '.join([alias, *args])}"
        if repair.settings:
            literals = [f"    {arg}={_literal(value)},  # from settings: {name}"
                        for arg, name, value in repair.settings]
            call += ",\n" + "\n".join(literals) + "\n    "
        suffix = _insertion(target.end_lineno, len(self.body.splitlines()[target.end_lineno - 1]))
        self.replace([*imports, (target, call + ")"), (suffix, f"  # rank {rank} of {count}: {repair.summary}")])

    def apply_datum(self, node: Any, branch: str, target: str, at: Any) -> None:
        from trid3nt.routines.to_datum import to_datum
        from .codegen import _literal

        if branch.startswith('slot:'):
            value = self.assignments().get(branch.partition(':')[2])
            if value is None:
                raise DeclarationError('Assign the surface link in case.py.', error_code='CASE_CHOICE_SPAN')
            alias, imports = self._binding(to_datum, 'to_datum')
            existing = ast.get_source_segment(self.body.decode(), value)
            args = f'{alias}, {_literal(target)}' + (f', at={_literal(at)}' if at is not None else '')
            end = _insertion(value.end_lineno, len(self.body.splitlines()[value.end_lineno - 1]))
            self.replace([*imports, (value, f'({existing}).pipe({args})'),
                          (end, '  # rank 1 of 1: align the vertical datum')])
            return
        call = _call_on(self, node.site, 'pipe')
        if call is None or not isinstance(call.func, ast.Attribute):
            raise DeclarationError('Assign the merge link directly in case.py.', error_code='CASE_CHOICE_SPAN')
        value = call.func.value if branch == 'parent' else next(
            (kw.value for kw in call.keywords if kw.arg == 'other'), None)
        if value is None:
            raise DeclarationError('State the surface on the merge link.', error_code='CASE_CHOICE_SPAN')
        alias, imports = self._binding(to_datum, 'to_datum')
        existing = ast.get_source_segment(self.body.decode(), value)
        args = f'{alias}, {_literal(target)}' + (f', at={_literal(at)}' if at is not None else '')
        end = _insertion(call.end_lineno, len(self.body.splitlines()[call.end_lineno - 1]))
        self.replace([*imports, (value, f'({existing}).pipe({args})'),
                      (end, '  # rank 1 of 1: align the vertical datum')])

    def _binding(self, fn: Any, name: str) -> tuple[str, list[tuple[ast.expr, str]]]:
        alias = f"_trid3nt_{name}"
        tree = self.tree()
        imports = [item for item in tree.body if isinstance(item, (ast.Import, ast.ImportFrom))
                   and any(binding.asname == alias for binding in item.names)]
        stored = any((isinstance(item, ast.Name) and item.id == alias and isinstance(item.ctx, ast.Store))
                     or (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                         and item.name == alias) for item in ast.walk(tree))
        if (len(imports) == 1 and isinstance(imports[0], ast.ImportFrom) and imports[0].module == fn.__module__
                and any(binding.name == fn.__name__ and binding.asname == alias for binding in imports[0].names)
                and not stored):
            return alias, []
        if imports or stored or any(isinstance(item, ast.Name) and item.id == alias for item in ast.walk(tree)):
            raise DeclarationError(f"Rename the existing case name {alias}.", error_code="CASE_CHOICE_SPAN")
        return alias, [(_insertion(_first_line(tree), 0), f"from {fn.__module__} import {fn.__name__} as {alias}\n")]

    def model(self, template: str | None = None, *, offered: list[Candidate] | None = None) -> Model:
        """The model the script declares as ``m``, its case-scope links read off the script; ``template`` names the
        one the caller expects, and none accepts whichever the script declares."""
        from trid3nt.assist.selection import source_snapshot
        from trid3nt.workspace.model import Model
        from trid3nt.workspace.pending import PendingModel

        if template is not None and (owner := self.owner()) is not None and owner != template:
            _model_conflict()
        namespace = {"__name__": "<run_path>", "__file__": str(self.path)}
        token = source_snapshot.set((self.path, self.body))
        try:
            script = self.tree()
            script.body = [stmt for stmt in script.body if not _model_run(stmt)]
            exec(compile(script, str(self.path), "exec"), namespace)  # noqa: S102 - the case's Python declaration
        except SyntaxError as error:
            raise DeclarationError(f"case.py:{error.lineno}:{error.offset}: correct the Python syntax.",
                                   error_code="CASE_SCRIPT_SYNTAX") from error
        finally:
            source_snapshot.reset(token)
        model = namespace.get("m")
        if isinstance(model, PendingModel) and model._case.root == self.path.parent:
            return model.expanded_model(self, expected=template, offered=offered)
        if not isinstance(model, Model) or model._case.root != self.path.parent:
            raise DeclarationError("case.py must state its model as m in this case.", error_code="CASE_SCRIPT_MODEL_REQUIRED")
        if template is not None and model._template.key != template:
            _model_conflict()
        from trid3nt.runtime.scratch import case_links

        object.__setattr__(model, "_scratch", case_links(namespace))
        return model


def _first_line(tree: ast.Module) -> int:
    """The line of the first statement after the docstring and the ``__future__`` imports, where an import goes."""
    for index, item in enumerate(tree.body):
        if not ((index == 0 and isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant)
                 and isinstance(item.value.value, str))
                or (isinstance(item, ast.ImportFrom) and item.module == "__future__")):
            return item.lineno
    return 1


def _span(node: ast.AST) -> tuple[int, int, int, int]:
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def _model_run(stmt: ast.stmt) -> bool:
    value = stmt.value if isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign)) else None
    return (isinstance(value, ast.Call) and isinstance(fn := value.func, ast.Attribute)
            and fn.attr == "run" and isinstance(fn.value, ast.Name) and fn.value.id == "m")


def _call_on(source: Source, site: Site | None, verb: str) -> ast.Call | None:
    if site is None or Path(site[0]).resolve() != source.path:
        return None
    calls = []
    for stmt in source.statements():
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            continue
        for call in ast.walk(stmt.value):
            if not isinstance(call, ast.Call):
                continue
            fn = call.func
            name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            if name == verb:
                if (_span(call) == site[1:] if len(site) == 5 else call.lineno <= site[1] <= call.end_lineno):
                    calls.append(call)
    return calls[0] if len(calls) == 1 else None


def _insertion(line: int, offset: int) -> ast.expr:
    return ast.Constant(value=None, lineno=line, end_lineno=line, col_offset=offset, end_col_offset=offset)


def _assignment(stmt: ast.stmt) -> tuple[str, ast.expr] | None:
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        target, value = stmt.targets[0], stmt.value
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        target, value = stmt.target, stmt.value
    else:
        return None
    if isinstance(target, ast.Attribute):
        if isinstance(target.value, ast.Name) and target.value.id == "m":
            return target.attr, value
        if (isinstance(target.value, ast.Attribute) and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "m"):
            return f"{target.value.attr}: {target.attr}", value
    if (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and target.value.id == "m"
            and isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str)):
        return target.slice.value, value
    return None


def _model_conflict() -> None:
    raise DeclarationError("This case already holds a different model. Open a new case for this model.",
                           error_code="CASE_MODEL_CONFLICT")


def _edit_conflict(line: int) -> None:
    raise DeclarationError(f"case.py:{line}: competing edits target the same declaration.",
                           error_code="CASE_SCRIPT_EDIT_CONFLICT")


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write(path: Path, body: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, prefix=".case-script-", delete=False) as staged:
        candidate = Path(staged.name)
        try:
            staged.write(body)
            staged.close()
            candidate.replace(path)
        finally:
            candidate.unlink(missing_ok=True)
