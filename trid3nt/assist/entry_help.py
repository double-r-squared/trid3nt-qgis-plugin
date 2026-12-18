"""Read the entry catalog and module dictionaries without running an entry."""

import inspect
from typing import Any

from trid3nt.entries import CATALOGS
from trid3nt.entry_rows import MESH_TEMPLATES
from trid3nt.errors import DeclarationError

from .connections import wire
from .inventory import Node, node as inventory_node
from .search import mesh_corpus


def _parameters(fn):
    return {name: {"required": value.default is inspect.Parameter.empty}
            for name, value in inspect.signature(fn).parameters.items()
            if value.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)}


def help(entry: str = "", *, keyword: str | list[str] = "",
         limit: int = 12) -> dict[str, Any]:
    """Describe one catalog entry, its parameters and declared kinds, or read a module's keyword dictionary.

    Use template:name, source:name, routine:name, qgis:name or mesh_op:name, or a unique bare name. A source name is a
    dotted path (publisher.dataset.layer); a mesh_op is an operation of a mesh (m.mesh.pipe(name, ...)), answered with
    its phase, parameters and a worked example.
    Use module:name or settings for dictionaries with an optional exact keyword.
    """
    from trid3nt.tools.meta.describe_keywords.describe_keywords import describe_keywords

    asked = entry.strip()
    if asked in {"h0", "min_edge_length", "min_edgelength", "maximum_area"}:
        from trid3nt.mesh.recipe import H0, MAXIMUM_AREA, MIN_EDGE

        parameter = {"h0": H0, "maximum_area": MAXIMUM_AREA}.get(asked, MIN_EDGE)
        return {"name": asked, "kind": "parameter", "description": parameter.doc_line,
                "exclusive_minimum": parameter.minimum, "units": parameter.units}
    kind, _, name = asked.partition(":")
    if kind == "mesh_op" or (kind not in CATALOGS and asked in mesh_corpus()):
        return _mesh_operation(name or asked)
    if (kind == "template" and name in MESH_TEMPLATES) or (kind not in CATALOGS and asked in MESH_TEMPLATES):
        return _mesh_template(name or asked)
    if kind == "module" or asked in {"", "settings"}:
        return describe_keywords(module=name if kind == "module" else asked,
                                 keyword=keyword, limit=limit)
    if kind not in CATALOGS:
        name = asked
        matches = [key for key, records in CATALOGS.items() if name in records]
        if len(matches) != 1:
            raise DeclarationError("Use a qualified catalog entry name.", error_code="ENTRY_HELP_NAME")
        kind, = matches
    if kind not in CATALOGS or name not in CATALOGS[kind]:
        raise DeclarationError("No such catalog entry.", error_code="ENTRY_HELP_NAME")
    indexed = CATALOGS[kind][name]
    step = inventory_node(name, kind)
    result = {"name": name, "kind": kind, "description": getattr(indexed.fn, "routing_doc", None)
              or inspect.getdoc(indexed.fn) or "", "parameters": _parameters(indexed.fn)}
    if kind == "source":
        from trid3nt.sources._router.registration import get_spec

        result["output"] = wire(step.output)
        if (spec := get_spec(name)) is not None:
            result["stac_id"] = step.facts["stac_id"]
            result["parameters"] = {key: value.model_dump(mode="json") for key, value in spec.params.items()}
            result["coverage"] = list(step.facts["coverage"])
    elif kind == "routine":
        result["operation"] = _operation(step)
    elif kind == "template":
        result["inputs"] = describe_keywords(template=name, keyword=keyword)
        result["ports"] = {port.name: wire(port) for port in step.inputs}
    elif kind == "qgis":
        from trid3nt import qgis_headless

        result["parameters"] = {item["name"]: {"required": not item["optional"], "type": item["type"],
                                               "description": item["description"]}
                                for row in qgis_headless.registry()["algorithms"] if row["id"] == name
                                for item in row["parameters"]}
        result["operation"] = _operation(step)
        result["available"], result["why_not"] = step.available, step.why_not
    return result


def _operation(step: Node) -> dict[str, Any]:
    """The ports a node states: what it takes first, what else it takes by name, what it gives."""
    return {"primary": wire(step.primary) if step.primary is not None else None,
            "secondary": {port.name: wire(port) for port in step.inputs[1:]},
            "output": wire(step.output), "passes_meaning": step.passes}


def _mesh_operation(name: str) -> dict[str, Any]:
    """One mesh operation as its declaration states it: what it does, where it runs, its parameters, a worked call."""
    entry = mesh_corpus().get(name)
    if entry is None:
        raise DeclarationError("No such mesh operation.", error_code="ENTRY_HELP_NAME")
    return {"name": name, "kind": "mesh_op", "mesher": "om2d", **{key: entry[key] for key in entry if key != "queries"}}


def _mesh_template(name: str) -> dict[str, Any]:
    """One mesh template: its mesher, the operations it pipes in order with their values, and its discovery text."""
    from trid3nt.templates import document

    doc = document(name)
    return {"name": name, "kind": "template", "mesh": True, "mesher": doc.mesher,
            "description": "\n\n".join(part for part in (doc.search.summary, doc.search.routing, doc.search.returns) if part),
            "values": doc.values,
            "operations": [{"op": op, "values": options} for step in doc.pipe for op, options in step.items()]}
