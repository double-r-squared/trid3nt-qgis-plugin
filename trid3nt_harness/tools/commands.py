"""The model's search, pick and help commands over the SDK."""
from __future__ import annotations

import json
from typing import Any, Literal

from trid3nt.tools import register_tool
from trid3nt_contracts.tool_registry import AtomicToolMetadata
from trid3nt_contracts.coverage import DATA_CLASSES


@register_tool(AtomicToolMetadata(name="search", ttl_class="live-no-cache"))
def search(kind: Literal["source", "templates", "algorithms", "settings", "keywords"], words: str,
           context: dict[str, Any] | None = None, limit: int = 8) -> str:
    """Search one entry kind and return ranked choices. Use context.on for the input of an algorithm.

    Search sources, templates, algorithms, settings or keywords before choosing. Give short words that describe
    one need; source context can state place, window and class, and keyword context names the module.
    """
    from trid3nt.assist.search import search as sdk_search

    rows = sdk_search(kind, words, context=context, limit=limit)
    lines = [f"{getattr(rows, 'handle', '')} {kind} for {words}"]
    for row in rows:
        status = "READY" if row.get("ready") else f"needs: {row.get('needs')}"
        lines.append(f"{row['k']}. {row['name']} - {row.get('what', '')} - {status} - {row.get('why', '')}")
    return "\n".join(lines)


@register_tool(AtomicToolMetadata(name="pick", ttl_class="live-no-cache"))
def pick(decisions: list[dict[str, Any]]) -> str:
    """Choose rows from searches in one batch and receive the resulting plan checklist.

    Each decision names a search handle or kind and either k or name. Supply on for a source or algorithm,
    values for stated arguments, and provenance for their origins. A batch is applied and planned once.
    """
    from trid3nt.assist.pick import pick as sdk_pick

    return sdk_pick(decisions).text


@register_tool(AtomicToolMetadata(name="help", ttl_class="live-no-cache"))
def help(name: str, kind: Literal["source", "template", "routine", "qgis", "module", "mesh_op"] | None = None) -> str:
    """Describe one exact known entry or dictionary; use search to discover entries first."""
    from trid3nt.assist.entry_help import help as sdk_help

    return json.dumps(sdk_help(f"{kind}:{name}" if kind else name), default=str, ensure_ascii=True)


search.tool_schema = {
    "type": "object", "properties": {
        "kind": {"type": "string", "enum": ["source", "templates", "algorithms", "settings", "keywords"], "description": "The entry kind to search."},
        "words": {"type": "string", "description": "Short words describing the entry needed."},
        "context": {"type": "object", "description": "Place, window, class, input variable or module limiting the search.", "properties": {
            "place": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 4}]},
            "window": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2}]}, "class": {"type": "string", "enum": list(DATA_CLASSES)},
            "on": {"type": "string"}, "module": {"type": "string"}}},
        "limit": {"type": "integer", "minimum": 1, "description": "Maximum number of ranked rows."}}, "required": ["kind", "words"]}
pick.tool_schema = {
    "type": "object", "properties": {"decisions": {"type": "array", "minItems": 1, "description": "The ordered batch of choices to apply before one plan.",
        "items": {"type": "object", "properties": {
            "search": {"type": "string"}, "kind": {"type": "string", "enum": ["source", "templates", "algorithms", "settings", "keywords"]},
            "k": {"type": "integer", "minimum": 1}, "name": {"type": "string"},
            "on": {"type": "string"}, "values": {"type": "object", "properties": {}},
            "provenance": {"type": "object", "additionalProperties": {"type": "string", "enum": ["stated", "derived", "template"]}}}, "additionalProperties": False}}},
    "required": ["decisions"]}
