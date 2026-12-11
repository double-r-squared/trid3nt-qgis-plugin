"""Lazy entry catalogs. Entry lookups never declare a session tool."""

from __future__ import annotations

import importlib
from functools import partial

from .assist.compatibility import ROUTINE_ROWS
from .entry_rows import DECLARED, FILE_TEMPLATES, LEGACY_SOURCES, QGIS
from .sources.declared import source_rows
from .tools import ToolRegistry, register_tool

CATALOGS = {kind: ToolRegistry() for kind in ("source", "template", "routine", "qgis")}


def register_entry(kind, metadata, **hints):
    return register_tool(metadata, _registry=CATALOGS[kind], **hints)


def entry_named(name: str):
    """Read an exact unqualified entry. Ambiguous names require a kind."""
    matches = [catalog for catalog in CATALOGS.values() if name in catalog]
    return matches[0][name] if len(matches) == 1 else None


def _load_source(name):
    from .sources._router.registration import register_source

    register_source(name)


def _load_template(name):
    from .templates import register

    register(name)


for _kind, _rows in (("source", LEGACY_SOURCES),
                     ("routine", [(name, module) for name, (module, _) in ROUTINE_ROWS.items()]), ("qgis", QGIS)):
    for _name, _module in _rows:
        CATALOGS[_kind].declare(_name, partial(importlib.import_module, _module))

for _name in (*FILE_TEMPLATES, *DECLARED):
    CATALOGS["template"].declare(_name, partial(_load_template, _name))

for _name in source_rows():
    CATALOGS["source"].declare(_name, partial(_load_source, _name))
