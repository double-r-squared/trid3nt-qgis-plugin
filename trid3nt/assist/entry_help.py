"""Read the entry catalog and module dictionaries without running an entry."""

import inspect
from typing import Any

from trid3nt.entries import CATALOGS
from trid3nt.errors import DeclarationError
from trid3nt.sources.declared import source_node
from trid3nt.tools import register_tool
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from .connections import wire
from .inventory import Node, node as inventory_node


def _parameters(fn):
    return {name: {"required": value.default is inspect.Parameter.empty}
            for name, value in inspect.signature(fn).parameters.items()
            if value.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)}


@register_tool(AtomicToolMetadata(name="help", ttl_class="live-no-cache"))
def help(entry: str = "", *, keyword: str | list[str] = "", query: str | list[str] = "",
         limit: int = 12) -> dict[str, Any]:
    """Describe one catalog entry, its parameters and declared kinds, or read a module's keyword dictionary.

    Use template:name, source:name, routine:name or qgis:name, or a unique bare name. A source name is a dotted
    path (publisher.dataset.layer); a source prefix (source:usgs) lists the sources and prefixes beneath it.
    Use module:name or settings for dictionaries with optional keyword or query.
    """
    from trid3nt.tools.meta.describe_keywords.describe_keywords import describe_keywords

    asked = entry.strip()
    kind, _, name = asked.partition(":")
    if kind == "module" or asked in {"", "settings"}:
        return describe_keywords(module=name if kind == "module" else asked,
                                 keyword=keyword, query=query, limit=limit)
    if kind not in CATALOGS:
        name = asked
        matches = [key for key, records in CATALOGS.items() if name in records]
        if not matches and source_node(name) is not None:
            matches = ["source"]
        if len(matches) != 1:
            raise DeclarationError("Use a qualified catalog entry name.", error_code="ENTRY_HELP_NAME")
        kind, = matches
    if kind == "source" and name not in CATALOGS["source"] and (node := source_node(name)) is not None:
        return {"name": name, "kind": kind, **node}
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
