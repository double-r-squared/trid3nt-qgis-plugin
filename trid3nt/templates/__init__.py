"""Registered templates and their phrasing, including the native model entries.

A file template is one yaml document under ``<engine>/<name>.yaml``; its case-script form is the
statements ``assist.expansion`` writes from it."""

from __future__ import annotations

from typing import Any

from trid3nt.entry_rows import FILE_TEMPLATES, TEMPLATES


_MODULES = dict(TEMPLATES)


def get(name: str) -> Any:
    """Resolve one workflow tool in the library, or return None."""
    from trid3nt.entries import CATALOGS

    entry = CATALOGS["template"].get(name)
    return entry if getattr(getattr(entry, "fn", None), "workflow", None) is not None else None


def names() -> tuple[str, ...]:
    """List the templates and bare entries without loading their engines."""
    from trid3nt.entries import CATALOGS

    return tuple(sorted(CATALOGS["template"]))


def document(name: str) -> Any:
    """The validated yaml document of a file template."""
    import yaml
    from trid3nt_contracts.template_file import TemplateFile

    return TemplateFile.model_validate(yaml.safe_load(FILE_TEMPLATES[name].read_text(encoding="utf-8")))


def source(name: str) -> bytes | None:
    """The case-script statements a file template declares, or None where there is no such file."""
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


def script_queries() -> dict[str, list[str]]:
    """The phrasing index for the templates that carry a single document."""
    return {name: document(name).search.queries for name in FILE_TEMPLATES}


def register_script(name: str) -> None:
    from trid3nt.runtime.workflow import workflow_tool
    from trid3nt.workspace.template import load

    doc = document(name).search.model_dump(exclude={"queries"})
    workflow = load(source(name), FILE_TEMPLATES[name], name=name)

    workflow_tool(workflow, doc)
