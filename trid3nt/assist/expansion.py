"""Expand a template's yaml into the case-script statements that declare the same model.

Each key of the document maps to one rule below, the same for every template and engine; the
engine only names where each callable and mesh recipe the document uses is imported from.
"""

from __future__ import annotations

from typing import Any, Mapping

from trid3nt_contracts.template_file import TemplateFile

__all__ = ["expand"]

_WIDTH = 100
_COMMENT = "#"


def expand(doc: TemplateFile, vocabulary: Mapping[str, str]) -> str:
    """The statements declaring ``doc``'s model, its imports first; a name the engine's vocabulary lacks refuses."""
    used: dict[str, None] = {}
    blocks: list[list[str]] = [[f"m = c.model({doc.model!r})"]]
    blocks.append([f"m.{name} = {_render(value, used, 0, len(name) + 5)}" for name, value in doc.inputs.items()])
    if doc.mesh_recipe is not None:
        used[doc.mesh_recipe] = None
        blocks.append([f"m.mesh_recipe = {doc.mesh_recipe}"])
    blocks.append([f"m.{name} = {_render(value, used, 0, len(name) + 5)}" for name, value in doc.keywords.items()])
    for name, preset in doc.presets.items():
        blocks.append([*(f"{_COMMENT} {line}" for line in preset.reason.splitlines()),
                       f"m.{name} = {_render(preset.value, used, 0, len(name) + 5)}"])
    blocks.append([f"m.{name} = {_render(value, used, 0, len(name) + 5)}" for name, value in doc.composites.items()])
    if doc.outputs:
        blocks.append([f"m.outputs = {_outputs(doc.outputs, used)}"])
    blocks.append([f"m.captions = {_render(doc.captions, used, 0, 13)}"] if doc.captions else [])
    blocks.append([f"m.review_title = {doc.review_title!r}"])
    if doc.sensitivity:
        blocks.append([f"m.sensitivity = {tuple(tuple(pair) for pair in doc.sensitivity)!r}"])
    return "\n".join(_imports(used, vocabulary) + ["", *_join(blocks)]) + "\n"


def _join(blocks: list[list[str]]) -> list[str]:
    lines: list[str] = []
    for block in blocks:
        if block:
            lines += ([""] if lines else []) + block
    return lines


def _imports(used: Mapping[str, None], vocabulary: Mapping[str, str]) -> list[str]:
    by_module: dict[str, list[str]] = {}
    for name in used:
        if name not in vocabulary:
            raise ValueError(f"{name!r} is not in the engine's vocabulary; it names {sorted(vocabulary)}.")
        by_module.setdefault(vocabulary[name], []).append(name)
    return [f"from {module} import {', '.join(sorted(names))}" for module, names in sorted(by_module.items())]


def _outputs(nodes: list[dict[str, Any]], used: dict[str, None]) -> str:
    items = [f"{_call(node, used, 4, 0)}.{node['publish']}()" for node in nodes]
    return "[\n" + "".join(f"    {item},\n" for item in items) + "]"


def _call(node: Mapping[str, Any], used: dict[str, None], indent: int, offset: int) -> str:
    name = node["call"]
    used[name.split(".")[0]] = None
    arguments = [_render(item, used, indent + 4, 0) for item in node.get("args", [])]
    arguments += [f"{key}={_render(item, used, indent + 4, len(key) + 1)}" for key, item in node.get("kwargs", {}).items()]
    return _fit(f"{name}(", arguments, ")", indent, offset)


def _render(value: Any, used: dict[str, None], indent: int, offset: int) -> str:
    """``indent`` is the column the statement's continuation lines sit at, ``offset`` what precedes this value on its line."""
    if isinstance(value, dict) and "find" in value:
        options = [f"{key}={_render(item, used, indent + 4, len(key) + 1)}" for key, item in value["find"].items()]
        return _fit("find(", options, ")", indent, offset)
    if isinstance(value, dict) and "call" in value:
        return _call(value, used, indent, offset)
    if isinstance(value, dict):
        rows = [f"{_render(key, used, 0, 0)}: {_render(item, used, indent + 4, 0)}" for key, item in value.items()]
        return _fit("{", rows, "}", indent, offset)
    if isinstance(value, list):
        return _fit("[", [_render(item, used, indent + 4, 0) for item in value], "]", indent, offset)
    return repr(value)


def _fit(opening: str, parts: list[str], closing: str, indent: int, offset: int) -> str:
    """One line when it fits, else one part per line indented under the statement."""
    flat = opening + ", ".join(parts) + closing
    if len(flat) + indent + offset <= _WIDTH and "\n" not in flat:
        return flat
    return opening + "\n" + "".join(f"{' ' * (indent + 4)}{part},\n" for part in parts) + " " * indent + closing
