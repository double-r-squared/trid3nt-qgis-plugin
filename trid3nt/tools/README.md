# `tools/` - the atomic-tool surface

The tool registry and the meta tools. `@register_tool(metadata)` records a function in `TOOL_REGISTRY` when its module
imports. Importing this package declares every tool by name (the source rows on the sources tree, the registration rows
in `rows.py`) and imports none of them: a tool's module loads when the tool is first read, `load_all()` reads every
one, and the daemon does at start-up. The sources, the mesh front, the engines and their templates live in their own
subsystems; only the registry and the meta tools wait here for the tool-surface leg.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The registry: the `@register_tool(metadata)` decorator, `TOOL_REGISTRY` (names known at import, entries read on first use), and the sorted snapshot the agent loop builds its tool declarations from. |
| `rows.py` | The registration rows: every decorator-registered tool by name with the module that registers it, before and after the source rows. |

## Subfolders

| folder | what it is |
| --- | --- |
| `meta/` | Calls about the system itself: `set_config`, which changes a setting after the person approves it on a card, and `describe_keywords`, what a carried module's dictionary says. |
