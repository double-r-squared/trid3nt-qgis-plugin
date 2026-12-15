"""Expand a template's yaml into the case-script statements that declare the same model.

One rule per kind of value, the same for every template and engine: a literal is itself, a ``find`` is
the search, a ``ref`` or ``text`` is its string, and a mapping whose one key is a name in the engine's
vocabulary is that thing with its own values. The engine only names where each such thing is imported
from and which inputs it declares. A ``ref`` in a find's ``region`` is the declaration the search is cut
to (``m.inputs.<name>``), as every ``ref`` in a find is the name it points at.
"""

from __future__ import annotations

from typing import Any, Collection, Mapping

from trid3nt_contracts.template_file import TemplateFile, bare_references

__all__ = ["expand"]

_WIDTH = 100
_COMMENT = "#"


def mesh_expression(name: str | None, recipe: Any, *, rank: int = 0, count: int = 0, summary: str = "",
                    op_choices: tuple = ()) -> str:
    """Render the named recipe as the replayable mesh chain."""
    rows = ["(c.mesh()" if name is None else f"(c.mesh({name!r})"]
    if rank:
        rows[0] += f"  # rank {rank} of {count}: {summary.splitlines()[0]}"
    for op in recipe.ops:
        args = ", ".join([repr(op.fn), *(f"{key}={value!r}" for key, value in op.kwargs.items())])
        comment = next((f"  # rank {k} of {total}: {text.splitlines()[0]}"
                        for held, k, total, text in op_choices if held == op.fn), "")
        rows.append(f" .pipe({args}){comment}")
    rows.append(")")
    return "\n".join(rows)


def expand(doc: TemplateFile, vocabulary: Mapping[str, str], inputs: Collection[str] = ()) -> str:
    """The statements declaring ``doc``'s model, its imports first; a name the engine does not declare refuses."""
    writer = _Writer(vocabulary, frozenset(doc.values), frozenset(inputs))
    def chain(held: Any) -> bool:
        value = held["value"] if isinstance(held, dict) and "reason" in held else held
        return isinstance(value, dict) and "find" in value and "fetch" in value

    writer.locals = {name for name, value in doc.values.items() if chain(value)} - writer.inputs
    if writer.locals & (set(vocabulary) | {"m", "c", "find"}):
        raise ValueError("A chain binding cannot shadow the model, find, or an engine vocabulary name.")
    blocks: list[list[str]] = [[f"m = c.model({doc.model!r})"]]
    previous = False
    for name, held in doc.values.items():
        reason, value = (held["reason"], held["value"]) if isinstance(held, dict) and "reason" in held else ("", held)
        for string in bare_references(value, writer.inputs - writer.values, name):
            raise ValueError(f"values.{name}: {string!r} is the name of an input; mark it {{ref: {string}}}")
        target = name if name in writer.locals else f"m.{name}"
        statement = [*(f"{_COMMENT} {line}" for line in reason.splitlines()),
                     f"{target} = {writer.render(value, 0, len(name) + 5)}"]
        writer.written.add(name)
        if blocks[-1] != blocks[0] and not reason and not previous:
            blocks[-1] += statement
        else:
            blocks.append(statement)
        previous = bool(reason)
    if doc.outputs.reads:
        blocks.append([f"m.outputs = {writer.outputs(doc.outputs.reads)}"])
    if doc.outputs.captions:
        blocks.append([f"m.captions = {writer.render(doc.outputs.captions, 0, 13)}"])
    if doc.outputs.sensitivity:
        blocks.append([f"m.sensitivity = {tuple(tuple(pair) for pair in doc.outputs.sensitivity)!r}"])
    lines = [line for index, block in enumerate(blocks) for line in ([""] if index else []) + block]
    return "\n".join([*writer.imports(), "", *lines]) + "\n"


class _Writer:
    def __init__(self, vocabulary: Mapping[str, str], values: frozenset[str], inputs: frozenset[str]):
        self.vocabulary = vocabulary
        self.values = values
        self.inputs = inputs
        self.used: dict[str, None] = {}
        self.locals: set[str] = set()
        self.written: set[str] = set()
        self.pipe_args = False
        self.reads_input = False

    def imports(self) -> list[str]:
        by_module: dict[str, list[str]] = {}
        for name in self.used:
            by_module.setdefault(self.vocabulary[name], []).append(name)
        lines = [f"from {module} import {', '.join(sorted(names))}" for module, names in sorted(by_module.items())]
        return [*lines, "from trid3nt import ref"] if self.reads_input else lines

    def outputs(self, reads: list[dict[str, Any]]) -> str:
        items = []
        for entry in reads:
            ((how, body),) = entry.items()
            read, *rest = body if isinstance(body, list) else [body]
            items.append(f"{self._thing(read, 4, 0)}.{how}({', '.join(self._parts(rest, 4))})")
        return "[\n" + "".join(f"    {item},\n" for item in items) + "]"

    def render(self, value: Any, indent: int, offset: int) -> str:
        """``indent`` is the column the statement's continuation lines sit at, ``offset`` what precedes this value on its line."""
        if isinstance(value, dict) and "template" in value and set(value) <= {"template", "values"}:
            from trid3nt.templates import mesh

            return mesh_expression(value["template"], mesh(value["template"], values=value.get("values")))
        if isinstance(value, dict) and "find" in value and "fetch" in value:
            result = self.render({"find": value["find"]}, indent, offset)
            fetch = value["fetch"]
            options = [repr(fetch["source"])] + [f"{key}={self.render(item, indent, 0)}"
                                                   for key, item in fetch.items() if key != "source"]
            result += ".fetch(" + ", ".join(options) + ")"
            for step in value.get("pipe", []):
                name, body = next(iter(step.items()))
                if name not in self.vocabulary:
                    raise ValueError(f"{name!r} is not in the engine's vocabulary")
                self.used[name] = None
                self.pipe_args = True
                try:
                    parts = [f"{key}={self.render(item, indent, 0)}" for key, item in body.items()]
                finally:
                    self.pipe_args = False
                result += ".pipe(" + ", ".join([name, *parts]) + ")"
            return result
        if isinstance(value, dict) and "find" in value:
            options = [f"{key}={self._region(item) if key == 'region' else self.render(item, indent + 4, len(key) + 1)}"
                       for key, item in value["find"].items()]
            return _fit("find(", options, ")", indent, offset)
        if isinstance(value, dict) and "ref" in value:
            if value["ref"] not in self.values | self.inputs:
                raise ValueError(f"ref {value['ref']!r} names no value of the template and no input of the engine.")
            if self.pipe_args and value["ref"] in self.locals:
                if value["ref"] not in self.written:
                    raise ValueError(f"chain ref {value['ref']!r} must name a prior chain")
                return value["ref"]
            if self.pipe_args:
                self.reads_input = True
                return f"ref({value['ref']!r})"
            return repr(value["ref"])
        if isinstance(value, dict) and "text" in value:
            return repr(value["text"])
        if isinstance(value, dict) and self._declared(value):
            return self._thing(value, indent, offset)
        if isinstance(value, dict):
            rows = [f"{self.render(key, 0, 0)}: {self.render(item, indent + 4, 0)}" for key, item in value.items()]
            return _fit("{", rows, "}", indent, offset)
        if isinstance(value, list):
            return _fit("[", [self.render(item, indent + 4, 0) for item in value], "]", indent, offset)
        return repr(value)

    def _region(self, value: Any) -> str:
        """The declaration a find is cut to: a ``ref`` to an input of the engine."""
        if not (isinstance(value, dict) and set(value) == {"ref"}) or value["ref"] not in self.inputs:
            raise ValueError(f"a find region is a ref to an input of the engine; got {value!r}.")
        return f"m.inputs.{value['ref']}"

    def _declared(self, value: dict) -> bool:
        return len(value) == 1 and next(iter(value)).split(".")[0] in self.vocabulary

    def _thing(self, node: Any, indent: int, offset: int) -> str:
        if not (isinstance(node, dict) and len(node) == 1):
            raise ValueError(f"a read or a thing is one name with its values; got {node!r}.")
        ((name, body),) = node.items()
        head = name.split(".")[0]
        if head not in self.vocabulary:
            raise ValueError(f"{head!r} is not in the engine's vocabulary; it names {sorted(self.vocabulary)}.")
        self.used[head] = None
        if body is None:
            return name
        return _fit(f"{name}(", self._parts(body if isinstance(body, list) else [body], indent + 4), ")", indent, offset)

    def _parts(self, given: list[Any], indent: int) -> list[str]:
        """Positional values, then a trailing mapping read as keyword values."""
        stated = bool(given) and isinstance(given[-1], dict) and not self._plain(given[-1])
        keywords = given[-1] if stated else {}
        parts = [self.render(item, indent, 0) for item in (given[:-1] if stated else given)]
        return parts + [f"{key}={self.render(item, indent, len(key) + 1)}" for key, item in keywords.items()]

    def _plain(self, value: dict) -> bool:
        return bool({"find", "ref", "text"} & set(value)) or self._declared(value)


def _fit(opening: str, parts: list[str], closing: str, indent: int, offset: int) -> str:
    """One line when it fits, else one part per line indented under the statement."""
    flat = opening + ", ".join(parts) + closing
    if len(flat) + indent + offset <= _WIDTH and "\n" not in flat:
        return flat
    return opening + "\n" + "".join(f"{' ' * (indent + 4)}{part},\n" for part in parts) + " " * indent + closing
