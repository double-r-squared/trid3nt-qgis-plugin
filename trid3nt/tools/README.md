# `tools/` - the atomic-tool surface

The tool registry and the meta tools. `@register_tool(metadata)` records a function in `TOOL_REGISTRY` at import time;
importing this package registers every source (`sources/`), derive function (`routines/`, `probe.py`, `qgis.py`,
`inputs/soil.py`, `render/`), solver tool and template. The sources, the mesh front, the engines and their templates
live in their own subsystems; only the registry and the meta tools wait here for the tool-surface leg.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The registry: the `@register_tool(metadata)` decorator, `TOOL_REGISTRY`, and the sorted snapshot the agent loop builds its tool declarations from. |

## Subfolders

| folder | what it is |
| --- | --- |
| `meta/` | Calls about the system itself: `set_config`, which changes a setting after the person approves it on a card, and `describe_keywords`, what a carried module's dictionary says. |
