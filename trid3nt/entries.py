"""Lazy entry catalogs. Entry lookups never declare a session tool."""

from __future__ import annotations

import importlib
from functools import partial

from .entry_rows import DECLARED, FILE_TEMPLATES, MESH_TEMPLATES, LEGACY_SOURCES, ROUTINES
from .qgis_headless import registry as qgis_registry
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


def _load_qgis(name):
    from .qgis import described

    described(name)


def _load_template(name):
    from .templates import register

    register(name)


for _kind, _rows in (("source", LEGACY_SOURCES),
                     ("routine", [(name, f"trid3nt.routines.{name}") for name in ROUTINES])):
    for _name, _module in _rows:
        CATALOGS[_kind].declare(_name, partial(importlib.import_module, _module))

for _name in (*FILE_TEMPLATES, *MESH_TEMPLATES, *DECLARED):
    CATALOGS["template"].declare(_name, partial(_load_template, _name))

for _row in qgis_registry()["algorithms"]:
    CATALOGS["qgis"].declare(_row["id"], partial(_load_qgis, _row["id"]))

for _name in source_rows():
    CATALOGS["source"].declare(_name, partial(_load_source, _name))
