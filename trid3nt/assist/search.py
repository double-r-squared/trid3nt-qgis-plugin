"""Ranked discovery across the SDK's entry and keyword catalogs."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from trid3nt.errors import DeclarationError
from .retrieval import _get_entry_index, _match_synthetic_queries, _tokenize, ranked_docs


def _place_sync(value: Any):
    from .place import _place

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_place(value))
    context = contextvars.copy_context()
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(context.run, lambda: asyncio.run(_place(value))).result()


def _sources(query: str, context: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    from trid3nt.runtime.match import Need, excluded, filled, match, needed, picked_row, shown_params, sources_with_coverage
    from .place import window_of

    bbox, lon, lat = _place_sync(context.get("place"))
    opens, until = window_of(context.get("window"))
    data_class = context.get("class")
    if not data_class:
        import inspect
        from trid3nt.entries import CATALOGS
        from trid3nt.sources._router.registration import get_spec
        from trid3nt_contracts.coverage import SourceChoice

        index = _get_entry_index("source")
        found = []
        for at, _ in ranked_docs(query, index)[:limit]:
            name = index.tool_names[at]
            spec = get_spec(name)
            if spec is None:
                params = inspect.signature(CATALOGS["source"][name].fn).parameters
                required = [key for key, param in params.items() if param.default is inspect.Parameter.empty
                            and param.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)]
                status = "needs: " + ", ".join(required) if required else "READY"
                request, box, accepts = {}, None, ""
            else:
                classes = sorted({row.data_class for row in spec.coverage})
                picked = SourceChoice(slot="query", data_class=classes[0] if classes else "query", picked=name)
                need = Need(slot="query", data_class=picked.data_class, lon=lon, lat=lat, opens=opens, until=until)
                request = filled(picked, "", bbox, need)
                status, box, accepts = shown_params(name, picked, request)
            found.append({"name": name, "what": index.descriptions[at], "ready": status == "READY",
                          "needs": [] if status == "READY" else status,
                          "why": _match_synthetic_queries(query, index.synthetic_queries[at]),
                          "request": request, "box": box, "also_accepts": accepts})
        return found
    from trid3nt_contracts.coverage import DATA_CLASSES
    if data_class not in DATA_CLASSES:
        raise DeclarationError("Unknown source data class.", error_code="SEARCH_DATA_CLASS")
    rows = [(name, row) for name, row in sources_with_coverage() if row.data_class == data_class]
    need = Need(slot=data_class, data_class=data_class, lon=lon, lat=lat,
                aoi=tuple(bbox) if bbox else None, opens=opens, until=until)
    choice = match(need, rows)
    lookup = {(name, row.kind): row for name, row in rows}
    found = []
    for option in choice.rows:
        coverage = lookup[(option.fetcher, option.kind)]
        if option.excluded and not (needed(option.fetcher, coverage, need) and not excluded(need, coverage, option.fetcher)):
            continue
        picked = choice.model_copy(update={"picked": option.fetcher, "rows": [option]})
        request = filled(picked, data_class, bbox, need)
        status, box, accepts = shown_params(option.fetcher, picked, request)
        row = picked_row(picked)
        found.append({"name": option.fetcher, "what": f"{option.kind} {data_class}",
                      "ready": status == "READY", "needs": [] if status == "READY" else status,
                      "why": option.distance or option.resolution, "request": request,
                      "box": box, "also_accepts": accepts,
                      "coverage": row.model_dump(mode="json") if row else None})
    return found


def _case_link(name: str):
    """Resolve the named case declaration for an algorithm's compatibility scope."""
    import ast
    from trid3nt.workspace.case import _BOUND
    from trid3nt.assist.source import _model_run

    held = _BOUND.get()
    if held is None:
        raise DeclarationError("Open a case to name an input.", error_code="SEARCH_CONTEXT")
    path = held[0].root / "case.py"
    if not path.exists():
        raise DeclarationError("The case has no declared input.", error_code="SEARCH_CONTEXT")
    tree = ast.parse(path.read_text())
    tree.body = [stmt for stmt in tree.body if not _model_run(stmt)]
    namespace = {"__name__": "<run_path>", "__file__": str(path)}
    exec(compile(tree, str(path), "exec"), namespace)  # noqa: S102 - the person's case declaration
    parts = name.split(".")
    if len(parts) == 1 and name.isidentifier():
        return namespace.get(name)
    if len(parts) == 2 and parts[0] == "m" and parts[1].isidentifier():
        model = namespace.get("m")
        if model is not None and parts[1] == "mesh":
            return model.mesh
        return model._chains.get(parts[1]) if model is not None else None
    raise DeclarationError("Name an input variable or model slot.", error_code="SEARCH_CONTEXT")


def _template_model(context: dict[str, Any]):
    from trid3nt.workspace.model import Model
    from trid3nt.workspace.case import _BOUND
    from trid3nt.assist.source import Source

    stated = context.get("on")
    if isinstance(stated, Model):
        return stated
    if stated is not None and stated not in ("m", "m.mesh"):
        raise DeclarationError("Template context names the model m.", error_code="SEARCH_CONTEXT")
    held = _BOUND.get()
    if held is None:
        if stated is not None:
            raise DeclarationError("Open a case to name a model.", error_code="SEARCH_CONTEXT")
        return None
    path = held[0].root / "case.py"
    if not path.exists():
        return None
    import ast

    body = path.read_bytes()
    tree = ast.parse(body)
    index = next((i for i, stmt in enumerate(tree.body)
                  if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                  and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "m"), None)
    if index is None:
        if stated is not None:
            raise DeclarationError("The case has no model m.", error_code="SEARCH_CONTEXT")
        return None
    tree.body = tree.body[:index + 1]
    declaration = ast.unparse(tree).encode()
    try:
        return Source(path, declaration, declaration).model()
    except DeclarationError as error:
        if stated is None and error.error_code == "CASE_CHOICE_RANK":
            return None
        raise


def _mesh_kinds(model: Any) -> set[str]:
    from trid3nt.inputs.slots import MESH

    rows = [row for row in model._workflow.inputs if row.slot is MESH]
    kinds = {kind for row in rows for kind in row.coercion.get("kinds", ())}
    recipe = getattr(model._workflow.template, "MESH", None)
    if not kinds and recipe is not None:
        kinds.add(recipe.kind)
    return kinds


class Found(list):
    """The ranked rows of one search. Made inside a bound case it carries the handle ``q<n>`` the case remembers it
    under, which a pick names; outside one ``handle`` is empty."""

    handle: str = ""
    kind: str = ""
    query: str = ""
    context: dict[str, Any]


@functools.lru_cache(maxsize=None)
def mesh_corpus() -> dict[str, Any]:
    """Every searchable mesh operation's one owning declaration: summary, queries, description, parameters, example."""
    import yaml
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "mesh/meshers/om2d_discovery.yaml"
    return yaml.safe_load(path.read_text())


@functools.lru_cache(maxsize=None)
def _mesh_index(mesher: str):
    from trid3nt.mesh.meshers import get_mesher, op_names
    from .retrieval import _assemble

    corpus = mesh_corpus()
    names = sorted(set(op_names(get_mesher(mesher))) & set(corpus))
    summaries = [corpus[name]["summary"] for name in names]
    queries = [corpus[name]["queries"] for name in names]
    index = _assemble(names, summaries, queries,
                      ["\n".join([name, summary, *qs]) for name, summary, qs in zip(names, summaries, queries)])
    return names, summaries, queries, index


def _mesh_operations(query: str, chain: Any) -> list[dict[str, Any]]:
    names, summaries, queries, index = _mesh_index(chain.recipe.mesher)
    return [{"name": names[i], "what": summaries[i], "ready": True, "needs": [],
             "why": _match_synthetic_queries(query, queries[i]), "mesh_operation": True}
            for i, _ in ranked_docs(query, index)]


def search(kind: str, query: str, *, context: dict[str, Any] | None = None, limit: int = 8) -> Found:
    """Return ranked entries in one kind, optionally scoped by place, time, module or input port. A bound case
    remembers the search under its next handle ``q<n>``, never reused."""
    context = context or {}
    if kind not in {"source", "templates", "algorithms", "settings", "keywords"}:
        raise DeclarationError("Choose source, templates, algorithms, settings or keywords.", error_code="SEARCH_KIND")
    if not isinstance(query, str) or not query.strip():
        return []
    if type(limit) is not int or limit < 1:
        raise DeclarationError("Search limit must be a positive integer.", error_code="SEARCH_LIMIT")
    mesh_scope = context.get("on") if kind == "algorithms" else None
    if isinstance(mesh_scope, str) and mesh_scope == "m.mesh":
        mesh_scope = _case_link(mesh_scope)
    from trid3nt.mesh.recipe import MeshChain

    if isinstance(mesh_scope, MeshChain):
        found = _mesh_operations(query, mesh_scope)
    elif kind == "source":
        found = _sources(query, context, limit)
    elif kind in {"settings", "keywords"}:
        from trid3nt.tools.meta.describe_keywords.describe_keywords import (
            _carried, _GLUE, _score, _words, describe_keywords, load_module_input, settings_dictionary,
        )
        module = "settings" if kind == "settings" else context.get("module", "")
        if not module:
            raise DeclarationError("Keyword search needs a module.", error_code="SEARCH_MODULE")
        result = describe_keywords(module=module, query=query, limit=limit)
        entries = [row for group in result.get("matches", []) for row in group["keywords"]]
        columns = result.get("calibration_columns", [])
        dictionary = settings_dictionary() if module.lower() == "settings" else load_module_input(
            module.lower(), directory=_carried()[module.lower()])
        slots = {slot.keyword: slot for slot in dictionary.values()}
        wanted = {word for word in _words(query) if word not in _GLUE}
        phrase = " ".join(_words(query))
        order = {slot.keyword: index for index, slot in enumerate(dictionary.values())}
        entries.sort(key=lambda row: (-_score(slots[row["keyword"]], wanted, phrase), order[row["keyword"]]))
        entries += columns
        found = [{"name": row["keyword"], "what": row.get("help", ""), "ready": True,
                  "needs": [], "why": row.get("rubrique", []), "entry": row} for row in entries]
    else:
        kinds = ("template",) if kind == "templates" else ("routine", "qgis")
        allowed = None
        if kind == "templates" and (model := _template_model(context)) is not None:
            from trid3nt.entry_rows import MESH_TEMPLATES
            from trid3nt.templates import document

            accepted = _mesh_kinds(model)
            allowed = {name for name in MESH_TEMPLATES if document(name).values.get("kind") in accepted}
        if kind == "algorithms" and "on" in context:
            from trid3nt.assist.connections import Need, candidates, link_port
            from trid3nt.assist.ports import Port
            from trid3nt.inputs.chain import Link
            on = context["on"]
            if isinstance(on, str):
                on = _case_link(on)
            if not isinstance(on, (Link, Port)):
                raise DeclarationError("Algorithm context needs a Link or Port.", error_code="SEARCH_CONTEXT")
            have = on if isinstance(on, Port) else link_port(on)
            allowed = {chain[0].id for chain in candidates(Need(have=have)) if len(chain) == 1}
        ranked = []
        for catalog in kinds:
            index = _get_entry_index(catalog)
            for at, score in ranked_docs(query, index):
                name = index.tool_names[at]
                if allowed is None or name in allowed:
                    ranked.append((score, name, index.descriptions[at],
                                   _match_synthetic_queries(query, index.synthetic_queries[at])))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        from trid3nt.assist.inventory import node
        from trid3nt.entries import CATALOGS

        found = []
        for _, name, what, why in ranked:
            library = next(scope for scope in kinds if name in CATALOGS[scope])
            step = node(name, library)
            missing = list(step.facts.get("required", ())) if step else []
            if step and not step.available:
                missing.append(step.why_not or "unavailable")
            found.append({"name": name, "what": what, "ready": not missing, "needs": missing, "why": why})
    rows = Found({"k": k, **row} for k, row in enumerate(found[:limit], 1))
    rows.kind, rows.query, rows.context = kind, query, dict(context)
    from trid3nt.workspace.case import _BOUND

    if (held := _BOUND.get()) is not None:
        rows.handle = f"q{len(held[0].searches) + 1}"
        held[0].searches[rows.handle] = rows
    return rows


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_MONTH = "|".join(month[:3] + "(?:" + month[3:] + ")?" if month != "may" else "may" for month in _MONTHS)
_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?)Z?)?\b")
_MONTH_YEAR = re.compile(rf"\b({_MONTH})\.?\s+((?:19|20)\d{{2}})\b", re.I)
_YEAR = re.compile(r"\b(?:in|during|for|of|from|since|until|to)\s+((?:19|20)\d{2})\b", re.I)
_RELATIVE = re.compile(
    rf"\b(?:(?:last|past|previous|this|next|coming)\s+(?:week|month|year|day|hour|summer|winter|spring|fall|autumn|{_MONTH})"
    r"|yesterday|today|tomorrow|tonight|recent(?:ly)?|currently|nowadays|latest|\d+\s+(?:hours?|days?|weeks?|months?|years?)\s+ago)\b",
    re.I)
_PAIR = re.compile(r"[\[(]\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*[\])]")
_BOX = re.compile(r"[\[(]\s*((?:-?\d+(?:\.\d+)?\s*,\s*){3}-?\d+(?:\.\d+)?)\s*[\])]")
_NAME = re.compile(r"\b(?:in|near|around|over|at|within|across|for|of|from)\s+"
                   r"([A-Z][\w.'-]*(?:(?:,\s*|\s+)(?:(?:of|de|la|le|del|du)\s+)?[A-Z][\w.'-]*)*)")
_NOT_PLACE = frozenset({*_MONTHS, *(month[:3] for month in _MONTHS), "monday", "tuesday", "wednesday", "thursday",
                        "friday", "saturday", "sunday", "the", "this", "last", "next", "a", "an"})
_JOINED = re.compile(r"\s*(?:to|through|thru|until|and|-)\s*", re.I)


@dataclass(frozen=True)
class Reading:
    """What the free words of a data question state: its class, place and window. ``None`` is not stated and
    ``...`` is stated ambiguously, so the line refuses until a person fills it."""

    data_class: Any
    place: Any = None
    window: Any = None


def _stamp(date: str, clock: str | None) -> str:
    return f"{date}T{clock}{':00' if clock and clock.count(':') == 1 else ''}Z" if clock else date


def _month_span(month: str, year: str) -> tuple[str, str]:
    import calendar

    number = [m[:3] for m in _MONTHS].index(month.lower()[:3]) + 1
    return (f"{year}-{number:02d}-01T00:00:00Z",
            f"{year}-{number:02d}-{calendar.monthrange(int(year), number)[1]:02d}T23:59:59Z")


def _window_in(text: str) -> tuple[Any, list[tuple[int, int]]]:
    """The window the words state, and the spans they state it in."""
    spans: list[tuple[int, int]] = []
    dates, ranges = [], []
    for found in _ISO.finditer(text):
        dates.append((found.start(), _stamp(found.group(1), found.group(2))))
        spans.append(found.span())
    for found in _MONTH_YEAR.finditer(text):
        ranges.append((found.start(), _month_span(found.group(1), found.group(2)), found.span()))
        spans.append(found.span())
    for found in _YEAR.finditer(text):
        if not any(start <= found.start(1) < end for start, end in spans):
            year = found.group(1)
            ranges.append((found.start(), (f"{year}-01-01T00:00:00Z", f"{year}-12-31T23:59:59Z"), found.span(1)))
            spans.append(found.span(1))
    if _RELATIVE.search(text) or (dates and ranges):
        return Ellipsis, spans
    if dates:
        stamps = sorted(stamp for _, stamp in dates)
        return (stamps[0] if len(stamps) == 1 else stamps if len(stamps) == 2 else Ellipsis), spans
    if len(ranges) == 1:
        return list(ranges[0][1]), spans
    if len(ranges) == 2:
        first, second = sorted(ranges)
        if _JOINED.fullmatch(text[first[2][1]:second[2][0]]):
            return [first[1][0], second[1][1]], spans
    return (Ellipsis if ranges else None), spans


def _place_in(text: str) -> tuple[Any, list[tuple[int, int]]]:
    """The place the words state - bracketed coordinates or a capitalised name after a preposition - and its spans."""
    spans, stated = [], []
    for found in _BOX.finditer(text):
        stated.append([float(part) for part in found.group(1).split(",")])
        spans.append(found.span())
    for found in _PAIR.finditer(text):
        if not any(start <= found.start() < end for start, end in spans):
            stated.append([float(found.group(1)), float(found.group(2))])
            spans.append(found.span())
    names = []
    for found in _NAME.finditer(text):
        also = re.match(r"\s*,?\s*(?:and|or|&)\s+([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)*)", text[found.end(1):])
        names.extend([also.group(1)] if also else [])
        tokens = [token for token in re.split(r"(?:,\s*|\s+)", found.group(1))]
        while tokens and tokens[-1].lower().rstrip(".") in _NOT_PLACE:
            tokens.pop()
        if tokens and tokens[0].lower() not in _NOT_PLACE:
            names.append(re.sub(r"\s+", " ", found.group(1)[:found.group(1).rfind(tokens[-1]) + len(tokens[-1])]))
            spans.append((found.start(1), found.start(1) + len(names[-1])))
    stated += list(dict.fromkeys(names))
    return (None if not stated else stated[0] if len(stated) == 1 else Ellipsis), spans


_GLUE_WORDS = frozenset({"of", "the", "in", "over", "near", "for", "and", "from", "at", "an", "to", "on", "with",
                         "around", "within", "across", "by", "data", "show", "get", "fetch", "find", "give"})


def _class_in(text: str) -> Any:
    """The data class the words state: the one class named in them, else the one class every source whose own
    discovery text holds all of the words serves."""
    from trid3nt_contracts.coverage import DATA_CLASSES

    named = {name for name in DATA_CLASSES if re.search(rf"\b{re.escape(name)}s?\b", text, re.I)}
    if named:
        return next(iter(named)) if len(named) == 1 else Ellipsis
    words = [word for word in _tokenize(text) if word not in _GLUE_WORDS and len(word) > 2]
    if not words:
        return Ellipsis
    from trid3nt.sources._router.registration import get_spec

    index = _get_entry_index("source")
    classes: set[str] = set()
    for name, tokens in zip(index.tool_names, index.corpus_tokens):
        held = set(tokens)
        if all(word in held or word.rstrip("s") in held or word + "s" in held for word in words):
            spec = get_spec(name)
            classes.update(row.data_class for row in spec.coverage) if spec is not None else None
    return next(iter(classes)) if len(classes) == 1 else Ellipsis


def read_query(text: str) -> Reading:
    """Read the class, place and window out of the free words of a data question, each only where the words
    state it without ambiguity."""
    window, window_spans = _window_in(text)
    place, place_spans = _place_in(text)
    rest = list(text)
    for start, end in (*window_spans, *place_spans):
        rest[start:end] = " " * (end - start)
    return Reading(_class_in("".join(rest)), place, window)
