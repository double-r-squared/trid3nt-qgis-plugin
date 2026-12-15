# `tools/` - tool surfacing for the model

The model commands wrap the SDK and dispatch normalizes their arguments. The registry itself is the SDK's
(`trid3nt/tools/`).

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The package door; loads the registry first. |
| `commands.py` | Model-facing search, pick and help wrappers over the SDK. |
| `tool_arg_normalizer.py` | Call-site kwargs cleanup, so an invented argument does not fail a call the tool could still take. |
