# `tools/` - the session tool surface

The session tool registry and the system metadata readers. `@register_tool(metadata)` records a function in
`TOOL_REGISTRY` when its module imports. SDK tool names come from `rows.py`. A tool's module loads on first lookup,
and the daemon calls `load_all()` at startup. Source, template, routine and QGIS entries are declared in the
SDK's entry catalogs.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The registry: the `@register_tool(metadata)` decorator, `TOOL_REGISTRY` (names known at import, entries read on first use), and the sorted snapshot the agent loop builds its tool declarations from. |
| `rows.py` | Each SDK tool's name and the module that registers it. |

## Subfolders

| folder | what it is |
| --- | --- |
| `meta/` | `set_config` changes a setting after approval. `describe_keywords` reads the structured dictionaries used by `trid3nt.help`. |
