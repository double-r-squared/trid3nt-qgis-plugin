"""The TRID3NT SDK: the domain - fetchers and derives, the mesh, the engines and their templates, the typed inputs,
the format set, the store, settings and credentials. It imports neither trid3nt_harness nor trid3nt_server."""

__all__ = ["case", "find", "help", "ref", "search", "select", "view"]


def __getattr__(name: str):
    # The front is imported on first use, so importing any one module of the SDK loads no template.
    if name == "case":
        from trid3nt.workspace import case

        return case
    if name == "find":
        from trid3nt.inputs.input import find

        return find
    if name == "ref":
        from trid3nt.inputs.chain import ref

        return ref
    if name == "help":
        from trid3nt.assist.entry_help import help

        return help
    if name == "search":
        from trid3nt.assist.search import search

        return search
    if name == "select":
        from trid3nt.assist.selection import select

        return select
    if name == "view":
        from trid3nt.workspace.view import view

        return view
    raise AttributeError(f"module 'trid3nt' has no attribute {name!r}")
