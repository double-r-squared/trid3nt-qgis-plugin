"""Edit and publish the direct declaration spans of a Python case script."""

from __future__ import annotations

import ast
from difflib import unified_diff
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any, Mapping

from trid3nt.errors import DeclarationError

if TYPE_CHECKING:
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
        return [item for stmt in self.tree().body
                for item in (stmt.body if _recipe_guard(stmt) else [stmt])]

    def tree(self) -> ast.Module:
        try:
            return ast.parse(self.body)
        except SyntaxError as error:
            raise DeclarationError(f"case.py:{error.lineno}:{error.offset}: correct the Python syntax.",
                                   error_code="CASE_SCRIPT_SYNTAX") from error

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
        if new:
            main = next((stmt for stmt in self.tree().body
                         if isinstance(stmt, ast.If) and ast.unparse(stmt.test) == "__name__ == '__main__'"), None)
            lines = self.body.splitlines(keepends=True)
            index = len(lines) if main is None else main.lineno - 1
            lines[index:index] = [("\n" + "\n".join(new) + "\n").encode()]
            self.body = b"".join(lines)

    def owner(self) -> str | None:
        for constructor in self.constructors():
            if constructor.func.attr != "model":
                return constructor.func.attr
            if constructor.args and isinstance(asked := constructor.args[0], ast.Constant):
                if isinstance(asked.value, str) and asked.value.isidentifier():
                    return asked.value
        return None

    def constructors(self) -> list[ast.Call]:
        declared = []
        for statement in self.statements():
            if (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                    and isinstance(target := statement.targets[0], ast.Name) and target.id == "m"
                    and isinstance(value := statement.value, ast.Call) and isinstance(fn := value.func, ast.Attribute)
                    and isinstance(fn.value, ast.Name) and fn.value.id == "c"):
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
        changes = [(offsets[node.lineno - 1] + node.col_offset,
                    offsets[node.end_lineno - 1] + node.end_col_offset, text.encode()) for node, text in edits]
        for start, end, patch in sorted(changes, reverse=True):
            self.body = self.body[:start] + patch + self.body[end:]

    def write(self) -> None:
        from trid3nt.workspace.lock import _held

        with _held(self.path.parent):
            if _bytes(self.path) != self.original:
                raise DeclarationError("case.py changed during fill.", error_code="CASE_SCRIPT_CHANGED")
            if self.body != self.original:
                _write(self.path, self.body)

    def model(self, template: str) -> Model:
        from trid3nt.workspace.model import Model

        if (owner := self.owner()) is not None and owner != template:
            _model_conflict()
        namespace = {"__name__": "<run_path>", "__file__": str(self.path)}
        try:
            exec(compile(self.body, str(self.path), "exec"), namespace)  # noqa: S102 - the case's Python declaration
        except SyntaxError as error:
            raise DeclarationError(f"case.py:{error.lineno}:{error.offset}: correct the Python syntax.",
                                   error_code="CASE_SCRIPT_SYNTAX") from error
        model = namespace.get("m")
        if not isinstance(model, Model) or model._case.root != self.path.parent:
            raise DeclarationError("case.py must state its model as m in this case.", error_code="CASE_SCRIPT_MODEL_REQUIRED")
        if model._template.key != template:
            _model_conflict()
        return model


def _call_on(source: Source, site: tuple[str, int] | None, verb: str) -> ast.Call | None:
    if site is None or Path(site[0]).resolve() != source.path:
        return None
    calls = []
    for stmt in source.statements():
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            continue
        call = stmt.value
        while isinstance(call, ast.Call):
            fn = call.func
            name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            if name == verb and call.lineno <= site[1] <= call.end_lineno:
                calls.append(call)
            call = fn.value if isinstance(fn, ast.Attribute) else None
    return calls[0] if len(calls) == 1 else None


def _recipe_guard(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.If) and ast.unparse(stmt.test) == "'c' in globals()"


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
