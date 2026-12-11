"""Read the entry catalog and module dictionaries without running an entry."""

from dataclasses import asdict, is_dataclass
import inspect
from typing import Any

from trid3nt.entries import CATALOGS
from trid3nt.errors import DeclarationError
from trid3nt.sources.declared import source_node
from trid3nt.tools import register_tool
from trid3nt_contracts.tool_registry import AtomicToolMetadata

from .compatibility import Kind, ROUTINE_KINDS, compatible_operations, declared_kind, link_kind, source_kind


def _wire(value: Any) -> Any:
    if is_dataclass(value):
        return _wire(asdict(value))
    if isinstance(value, dict):
        return {key: _wire(item) for key, item in value.items()}
    if isinstance(value, frozenset):
        return sorted(value)
    if isinstance(value, tuple):
        return [_wire(item) for item in value]
    return value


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
    result = {"name": name, "kind": kind, "description": getattr(indexed.fn, "routing_doc", None)
              or inspect.getdoc(indexed.fn) or "", "parameters": _parameters(indexed.fn)}
    if kind == "source":
        from trid3nt.sources._router.registration import get_spec

        result["output"] = _wire(source_kind(name))
        if (spec := get_spec(name)) is not None:
            result["stac_id"] = spec.stac_id
            result["parameters"] = {key: value.model_dump(mode="json") for key, value in spec.params.items()}
            result["coverage"] = [row.model_dump(mode="json") for row in spec.coverage]
    elif kind == "routine":
        result["operation"] = _wire(ROUTINE_KINDS[name])
    elif kind == "template":
        result["inputs"] = describe_keywords(template=name, keyword=keyword)
    elif kind == "qgis":
        from .compatibility import QGIS_KINDS

        operation = QGIS_KINDS.get(name)
        result["verified"] = operation is not None
        if operation is not None:
            result["operation"] = _wire(operation)
            result["capability"] = {"provider": name.partition(":")[0], "output": "OUTPUT"}
    return result


def link_help(link, destination: Kind | dict | None = None) -> dict[str, Any]:
    upstream = link_kind(link)
    if isinstance(destination, dict):
        destination = declared_kind(destination)
    return {"output": _wire(upstream),
            "operations": [help(f"routine:{name}") for name in compatible_operations(upstream, destination)]}
