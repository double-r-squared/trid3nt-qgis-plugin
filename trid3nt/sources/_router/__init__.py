"""Generic data-router engine: a declared row becomes a fetch tool.

A helper package, not a tool. Importing it loads no submodule, walks no tree and registers nothing; the tool
registry reads the rows off the tree and ``registration.register_source`` promotes one on first use."""
