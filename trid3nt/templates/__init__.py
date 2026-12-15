"""Registered templates and their phrasing, including the native model entries.

A file template is one yaml document under ``<engine>/<name>.yaml``; its case-script form is the statements
``assist.expansion`` writes from it. An entry an engine declares with no yaml of its own (a bare model, a stage) is a
``Declared`` row in the engine's ``bare.py``, with its search text in the engine's ``entries.yaml``; its case-script
form is the one statement that opens it."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

from trid3nt.entry_rows import DECLARED, FILE_TEMPLATES, MESH_TEMPLATES


def get(name: str) -> Any:
    """Resolve one workflow tool in the library, or return None."""
    from trid3nt.entries import CATALOGS

    entry = CATALOGS["template"].get(name)
    return entry if getattr(getattr(entry, "fn", None), "workflow", None) is not None else None


def names() -> tuple[str, ...]:
    """List the templates and bare entries without loading their engines."""
    from trid3nt.entries import CATALOGS

    return tuple(sorted(CATALOGS["template"]))


def declared(name: str) -> Any:
    """The ``Declared`` row of an entry with no yaml template of its own."""
    return importlib.import_module(DECLARED[name]).DECLARED[name]


def search(name: str) -> Any:
    """The validated search text of a template or a declared entry."""
    import yaml
    from trid3nt_contracts.template_file import TemplateSearch

    if name in FILE_TEMPLATES or name in MESH_TEMPLATES:
        return document(name).search
    entries = Path(__file__).parents[1].joinpath(*DECLARED[name].split(".")[1:-1], "entries.yaml")
    return TemplateSearch.model_validate(yaml.safe_load(entries.read_text(encoding="utf-8"))[name])


def document(name: str) -> Any:
    """The validated yaml document of a file template."""
    import yaml
    from trid3nt_contracts.template_file import MeshTemplateFile, TemplateFile

    path = (FILE_TEMPLATES | MESH_TEMPLATES)[name]
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    return (MeshTemplateFile if "mesher" in body else TemplateFile).model_validate(body)


def mesh(name: str, *, values: dict[str, dict[str, Any]] | None = None) -> Any:
    """Load a mesh template through the template document loader."""
    from trid3nt.mesh.recipe import build_recipe, mesh_op

    if name not in MESH_TEMPLATES:
        raise ValueError(f"Unknown mesh template {name!r}.")
    doc = document(name)
    def resolve(value: Any) -> Any:
        if isinstance(value, dict):
            if set(value) == {"ref"}:
                return value["ref"]
            return {key: resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [resolve(item) for item in value]
        return value
    changes = values or {}
    names = {name for step in doc.pipe for name in step}
    if set(changes) - names:
        raise ValueError(f"Mesh template {name!r} has no operations {sorted(set(changes) - names)}.")
    return build_recipe(mesher=doc.mesher, **resolve(doc.values),
                        ops=[mesh_op(op, **{**resolve(options), **resolve(changes.get(op, {}))})
                             for step in doc.pipe for op, options in step.items()])


def source(name: str) -> bytes | None:
    """The case-script statements an entry declares, or None where there is no such entry."""
    if name in DECLARED:
        return f"m = c.model({name!r})\n".encode()
    if name not in FILE_TEMPLATES or not FILE_TEMPLATES[name].is_file():
        return None
    from trid3nt.assist.expansion import expand

    doc = document(name)
    interface = _interface(doc.model)
    return expand(doc, interface.vocabulary, [*(row.name for row in interface.rows), *interface.produced]).encode()


def _interface(model: str) -> Any:
    entry = get(model)
    bare = getattr(getattr(entry, "fn", None), "workflow", None)
    if getattr(bare, "interface", None) is None:
        raise ValueError(f"{model!r} is not a bare model with an input interface.")
    return bare.interface


def queries() -> dict[str, list[str]]:
    """The phrasing index of every template and declared entry."""
    return {name: search(name).queries for name in (*FILE_TEMPLATES, *MESH_TEMPLATES, *DECLARED)}


def register(name: str) -> None:
    """Register one entry as a tool: its workflow and its search text."""
    if name in MESH_TEMPLATES:
        from trid3nt.entries import register_entry
        from trid3nt_contracts.tool_registry import AtomicToolMetadata

        def entry():
            return mesh(name)

        info = search(name)
        entry.__doc__ = f"{info.summary}\n\n{info.routing}\n\n{info.returns}"
        register_entry("template", AtomicToolMetadata(name=name, ttl_class="live-no-cache", tier="template"))(entry)
        return
    from trid3nt.runtime.workflow import workflow_tool

    if name in DECLARED:
        workflow = declared(name).build()
    else:
        from trid3nt.workspace.template import load

        workflow = load(source(name), FILE_TEMPLATES[name], name=name)
    workflow_tool(workflow, search(name).model_dump(exclude={"queries"}))
