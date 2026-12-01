"""Registered templates and their phrasing, including the native model entries."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from trid3nt.tools.rows import SCRIPT_TEMPLATES, TEMPLATE_HEAD, TEMPLATE_TAIL


_MODULES = dict((*TEMPLATE_HEAD, *TEMPLATE_TAIL))


def get(name: str) -> Any:
    """Resolve one workflow tool in the library, or return None."""
    from trid3nt.tools import TOOL_REGISTRY

    entry = TOOL_REGISTRY.get(name) if name in _MODULES else TOOL_REGISTRY.peek(name)
    return entry if getattr(getattr(entry, "fn", None), "workflow", None) is not None else None


def names() -> tuple[str, ...]:
    """List the templates and bare entries without loading their engines."""
    from trid3nt.tools import TOOL_REGISTRY

    return tuple(sorted(name for name in TOOL_REGISTRY if name in _MODULES or get(name) is not None))


def _script_path(name: str) -> Path:
    return Path(__file__).parent.joinpath(*_MODULES[name].split(".")[2:]).with_suffix(".py")


def _phrasing(name: str) -> dict[str, Any]:
    import yaml

    return yaml.safe_load(_script_path(name).with_suffix(".yaml").read_text(encoding="utf-8"))


def script_queries() -> dict[str, list[str]]:
    """The phrasing index for the templates that carry a single document."""
    return {name: _phrasing(name)["queries"] for name in SCRIPT_TEMPLATES}


def register_script(name: str) -> None:
    from trid3nt.runtime.workflow import workflow_tool
    from trid3nt.workspace.template import load

    path = _script_path(name)
    doc = _phrasing(name)
    doc.pop("queries")
    workflow = load(path.read_bytes(), path, name=name)

    def adapt(wire: dict) -> dict:
        keywords = wire.get("keywords")
        if not isinstance(keywords, dict):
            return wire
        adapted = workflow.template.INTERFACE.replay_keywords(keywords)
        return {**wire, "keywords": adapted} if adapted != keywords else wire

    workflow_tool(workflow, doc, adapt=adapt)


def script_module(module: str) -> Any:
    """Resolve imports of a template module while reading historical Python pins."""
    name = next((name for name in SCRIPT_TEMPLATES if _MODULES[name] == module), None)
    if name is None:
        return None
    from types import ModuleType

    fn = get(name).fn
    workflow = fn.workflow
    namespace = ModuleType(module)
    vars(namespace).update(vars(workflow.template))
    namespace.INPUTS = type("Inputs", (), {row.name: row for row in workflow.inputs})
    setattr(namespace, name, fn)
    return namespace
