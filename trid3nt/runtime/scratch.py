"""Case-scope data links, resolved without a model.

A link a case.py assigns to a variable that no model slot consumes asks the world at its own place and window (else
the case's area), reaches the map through the fetch's ``purpose``, and is pinned in the case's lock like a model's
fetch. It resolves where its case plans or where a person resolves it, never where the script assigns it: the same
expression assigned to a model slot (``m.bed = find(...).fetch(1)``) is read at the model's place and time, and a
script is executed again for every edit the fill makes.
"""

from __future__ import annotations

import hashlib
import re
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Mapping

from trid3nt.assist.selection import Choice, ExpandLink
from trid3nt.errors import DeclarationError, DeclarativeError
from trid3nt.inputs.chain import Link
from trid3nt.inputs.input import Input
from trid3nt.settings import setting
from trid3nt.workspace.link_lock import SCHEMA_VERSION, graphs, sweep
from trid3nt.workspace.lock import Lock, _held

__all__ = ["SCRATCH", "auto_bind", "case_links", "publish", "resolve_case_links", "resolve_link", "unbound"]

#: The key of the case's graph of unbound case-scope links in the lock's link table.
SCRATCH = "scratch"


def case_links(namespace: Mapping[str, Any]) -> dict[str, Link]:
    """The chains a case.py holds under a plain variable name, each one fetching or piping a find."""
    return {name: value for name, value in namespace.items()
            if not name.startswith("_") and isinstance(value, Link) and value.kind in {"fetch", "pipe"}}


def unbound(model: Any) -> dict[str, Link]:
    """The case-scope links no slot of the model consumes, directly or as the upstream of one that does."""
    from .chains import _addresses

    consumed = set(_addresses(model._chains)[0]) if model._chains else set()
    # A slot's typed form is a copy of its link made at the same call site.
    sites = {link.site for link in consumed if link.site is not None}
    return {name: link for name, link in model._scratch.items() if link not in consumed and link.site not in sites}


def _free(model: Any, row: Input) -> bool:
    """Whether the person has bound nothing to the slot: the template's own find is not a binding."""
    name = row.name
    return not (name in model._stated or name in model._plan or name in model._keywords or name in model._taken
                or name in model._missing or (name in model._chains and model._chains[name] is not row.default))


def _fits(link: Link, row: Input) -> bool:
    """Whether the class a link gives is one the slot reads."""
    from trid3nt.assist.connections import link_port
    from trid3nt.assist.ports import satisfies

    from .chains import _destination

    if link.kind == "fetch" and isinstance(link.action, Choice):
        return link.head.options.get("data_class") in row.slot.classes
    return satisfies(link_port(link), _destination(row))


def auto_bind(model: Any) -> None:
    """Assign each unbound case-scope link to the one free slot of its class, writing ``m.<slot> = <variable>`` into
    case.py. A link whose class fits several free slots, or a slot several links fit, stays unbound."""
    from trid3nt.assist.source import Source, _bytes, _insertion, _model_run

    if not (links := unbound(model)):
        return
    rows = [row for row in model._workflow.inputs
            if row.is_row and row.slot is not None and row.slot.classes and _free(model, row)]
    fits = {name: [row.name for row in rows if _fits(link, row)] for name, link in links.items()}
    taken = [slot for slots in fits.values() for slot in slots]
    pairs = [(slot, name) for name, slots in fits.items() if len(slots) == 1 and taken.count(slots[0]) == 1
             for slot in slots]
    path = model._case.root / "case.py"
    original = _bytes(path)
    if not pairs or original is None:
        return
    source = Source(path, original, original)
    lines = [f"m.{slot} = {name}" for slot, name in pairs]
    run = next((stmt for stmt in source.statements() if _model_run(stmt)), None)
    if run is None:
        source.insert(lines)
    else:
        source.replace([(_insertion(run.lineno, 0), "\n".join(lines) + "\n")])
    replay = source.model(model._template.key)
    source.write()
    model._adopt(replay)


async def resolve_case_links(model: Any, collect: list[Any] | None = None) -> None:
    """Bind, then resolve, the case-scope links a model's case.py holds; what they fetched is pinned in the lock.
    The first link that refuses stops it; with ``collect`` every link is evaluated and each one's checklist row is
    appended there, the resolved ones pinned beside the refused."""
    auto_bind(model)
    links = unbound(model)
    if not links and SCRATCH not in graphs(model._case.lock.data):
        return
    await _resolve(model._case, links, SCRATCH, model, collect=collect)


def resolve_link(link: Link, name: str = "") -> Any:
    """Resolve one link without a model -> its value, pinned in the lock of the case it resolves in. The case is
    the bound one, else the one whose own case.py declared the link; with neither the resolve refuses."""
    from trid3nt.workspace.case import _BOUND, Case
    from trid3nt.workspace.cases import CASE_FILE
    from trid3nt.workspace.runner import blocking

    held = _BOUND.get()
    site = Path(link.site[0]).resolve() if link.site else None
    if held is not None:
        case, bind = held[0], False
    elif site is not None and site.name == "case.py" and (site.parent / CASE_FILE).is_file():
        case, bind = Case(site.parent), True
    else:
        raise DeclarationError("Resolving a link reads and pins data in a case: bind one with "
                               "`with case.bound():`, or declare the link in that case's own case.py.",
                               error_code="CASE_UNBOUND")
    head = link.head.options.get("data_class")
    label = re.sub(r"\W", "_", name or f"{head if isinstance(head, str) else 'link'}_{_digest(link)}")
    if not name:
        label = label.strip("_") or "link"
    with case.bound() if bind else nullcontext():
        return blocking(lambda: _resolve(case, {label: link}, f"{SCRATCH}:{label}", None, decode=True))[label]


def _digest(link: Link) -> str:
    from .chains import declaration

    from trid3nt.workspace.link_lock import digest

    return digest(declaration({"link": link}))[:8]


async def _resolve(case: Any, links: Mapping[str, Link], key: str, model: Any, *, decode: bool = False,
                   collect: list[Any] | None = None) -> dict[str, Any]:
    """Evaluate ``links`` at their own scope and publish the graph under ``key``; a ranked choice is written into
    case.py where the model's script states it, else it refuses naming the entry the rank reaches."""
    from trid3nt.assist.codegen import chain_gaps
    from trid3nt.assist.place import case_area
    from trid3nt.workspace.checklist import RESOLVED, Row, of_error, pinned

    from . import fill
    from .chains import Chains, bound

    choices: dict[str, tuple[int, int]] = {}
    for _ in range(int(setting("MAX_ROUNDS"))):
        held: dict[str, Row] = {}
        todo = dict(links)
        for name, link in links.items():
            if gaps := chain_gaps(link):
                site = gaps[0].site
                where = f"case.py:{site[1]}: " if site else ""
                stated = ", ".join(f"{gap.verb}.{gap.argument}" for gap in gaps)
                error = DeclarationError(f"{where}state {stated}.", error_code="CASE_VALUE_REQUIRED")
                if collect is None:
                    raise error
                held[name] = of_error(name, error.error_code, str(error))
                del todo[name]
        scratch = case.root / "cache" / "chain-values"
        scratch.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=scratch) as pending:
            chains = Chains(Lock(case.root), key, todo, {}, Path(pending), choices=choices)
            env = fill._Env(data={}, workflow=key, area=case_area())
            values: dict[str, Any] = {}
            with bound(chains):
                try:
                    for name, link in todo.items():
                        decl = Input(name=name, data_class=link.head.options.get("data_class", ""))
                        try:
                            stored = await chains._evaluate(env, decl, link)
                        except DeclarativeError as refused:
                            if collect is None:
                                raise
                            held[name] = of_error(name, refused.error_code, str(refused),
                                                  blocked_on=getattr(refused, "blocked_on", ()))
                            continue
                        fetch = link
                        while fetch.kind != "fetch" and isinstance(fetch.parent, Link):
                            fetch = fetch.parent
                        if fetch.kind == "fetch":
                            fill._chain_feedback(env, decl, chains.rows[chains.addresses[fetch]])
                        if decode:
                            values[name] = chains.values.decode(stored)
                except ExpandLink as edit:
                    links = _written(case, model, chains, edit, choices)
                    continue
            publish(case.root, chains, key, carry=collect is not None)
            if collect is not None:
                graph = chains.record()
                named = {row.name for row in collect}
                collect.extend(held.get(name) or Row(name, RESOLVED, pinned(graph, name))
                               for name in links if name not in named)
            return values
    raise DeclarationError("case.py changed while its data links resolved.", error_code="CASE_REVIEW_EXHAUSTED")


def _written(case: Any, model: Any, chains: Any, edit: ExpandLink, choices: dict[str, tuple[int, int]]) -> dict[str, Link]:
    """Write the entry a rank chose into case.py, run the script again, and return the links it now holds."""
    from trid3nt.assist.source import Source, _bytes

    path = case.root / "case.py"
    original = _bytes(path)
    site = edit.node.action.site
    if model is None or original is None or Path(site[0]).resolve() != path:
        raise DeclarationError(f"Name the choice in case.py: rank {edit.rank} of {edit.count} is {edit.entry.name}.",
                               error_code="CASE_CHOICE_SPAN")
    if edit.node.action.revision != hashlib.sha256(original).hexdigest():
        raise DeclarationError("case.py changed before link selection.", error_code="CASE_SCRIPT_CHANGED")
    source = Source(path, original, original)
    source.expand_link(edit)
    replay = source.model(model._template.key)
    source.write()
    if edit.node.kind == "fetch":
        choices[chains.addresses[edit.node]] = (edit.rank, edit.count)
    model._adopt(replay)
    return unbound(model)


def publish(root: Path, chains: Any, key: str, *, carry: bool = False) -> None:
    """The graph the evaluation built, written to the lock with the files it keeps. With ``carry`` the rows of the
    addresses it did not reach stay pinned beside the new ones."""
    graph = chains.record(carry)
    with _held(root):
        lock = Lock(root)
        if graphs(lock.data).get(key, {}) != chains.old:
            raise DeclarationError("This case's data links changed while they resolved.",
                                   error_code="CHAIN_FILL_CONFLICT")
        with chains.values.publish(chains.rows if carry else graph["links"], chains.old):
            lock.data.setdefault("chains", {"version": SCHEMA_VERSION, "models": {}})["models"][key] = graph
            lock.save()
        sweep(lock, chains.old)
