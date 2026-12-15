"""THE LIBRARY: what is here to run, and what data there is to run it on.

Every registered tool under the subsystem it belongs to, every row under the
class and kind the match sorts on, and every credential a keyed row declares.
All of it is sorted here, because the panels that read it never re-sort, and
every fact is metadata the tool or the row already carries."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from aiohttp import web

from trid3nt_server.server.protocol.http.transport import HttpError, failure, json_reply

#: module prefix -> the subsystem a tool listed under it belongs to. First match
#: wins, so the order is the specificity order; ``tier="template"`` is read off
#: the metadata before this table, because a template is a subsystem by what it
#: is rather than by where it sits.
_SUBSYSTEM_BY_MODULE: tuple[tuple[str, str], ...] = (
    ("trid3nt.sources", "fetchers"),
    ("trid3nt.routines", "derives"),
    ("trid3nt.inputs.soil", "derives"),
    ("trid3nt.probe", "derives"),
    ("trid3nt.qgis", "derives"),
    ("trid3nt.render.charts", "derives"),
    ("trid3nt.render.restyle", "derives"),
    ("trid3nt_harness.tools.commands", "search"),
    ("trid3nt.render", "render"),
    ("trid3nt.mesh", "mesh"),
    ("trid3nt.solver", "solver"),
    ("trid3nt_server.server.dispatch.case_run", "solver"),
    ("trid3nt.runtime", "runtime"),
    ("trid3nt.engines.telemac", "engine"),
    ("trid3nt_harness.inputs.gate", "gates"),
    ("trid3nt.tools.meta", "meta"),
    ("trid3nt.assist.entry_help", "meta"),
)

#: The order the subsystems are listed in: what a run is made of, then what it
#: is made from, then the operations beside them. A subsystem this tuple does
#: not name is listed after these, alphabetically.
_SUBSYSTEM_ORDER: tuple[str, ...] = (
    "templates", "fetchers", "mesh", "derives", "render", "solver", "runtime",
    "engine", "search", "gates", "meta",
)

#: How many tools one library search ranks, the ceiling the search tool clamps
#: to, so the person and the model are answered off one shortlist.
_SEARCH_TOP_K = 25

_LIBRARY_CACHE: dict[str, Any] | None = None


def _facet_str(value: Any) -> str | None:
    """Coerce a metadata facet (enum / str / None) to a plain string or None."""
    if value is None:
        return None
    s = str(value)
    return s or None


def _subsystem_of(entry: Any) -> str:
    """Which subsystem one registered tool belongs to; a module under no known
    prefix is listed as ``other`` rather than dropped, so the listing can never
    be quietly shorter than the registry."""
    if _facet_str(getattr(entry.metadata, "tier", None)) == "template":
        return "templates"
    module = str(entry.module)
    for prefix, subsystem in _SUBSYSTEM_BY_MODULE:
        if module.startswith(prefix):
            return subsystem
    return "other"


def _tool_entry(name: str, entry: Any) -> dict[str, Any]:
    """One tool as the library states it: the name a direct run takes, the
    docstring in its routing spelling where the tool declares one, and the
    metadata facets the tool already carries."""
    meta = entry.metadata
    doc = (getattr(entry.fn, "routing_doc", None) or entry.fn.__doc__ or "").strip()
    facts: dict[str, Any] = {
        "engine": _facet_str(getattr(meta, "engine", None)),
        "tier": _facet_str(getattr(meta, "tier", None)),
        "source_class": _facet_str(meta.source_class),
        "cacheable": bool(meta.cacheable) or None,
    }
    return {
        "name": name,
        "description": doc,
        "facts": {k: v for k, v in facts.items() if v is not None},
    }


def _row_name(fetcher: str, row: Any) -> str:
    """What names one row under its class and kind: the request values it is fetched under, which
    are the only thing separating two rows of one fetcher there. A row asked under nothing takes the fetcher's name."""
    asked = " ".join(f"{k}={row.ask[k]}" for k in sorted(row.ask))
    return asked or fetcher


def _data_entry(fetcher: str, row: Any) -> dict[str, Any]:
    """One row as the library states it: the fetcher that answers it,
    the row's own words for what it covers, and its cell, window and datum."""
    window = row.window
    facts: dict[str, Any] = {
        "cell_m": row.resolution_m,
        "records": "per instant" if window.series else "measured once",
        "earliest": window.earliest,
        "latest": window.latest,
        "cadence": window.cadence,
        "datum": row.datum,
        "extent": row.extent.kind,
        "reach_km": row.reach_km,
    }
    return {
        "name": _row_name(fetcher, row),
        "fetcher": fetcher,
        "description": row.extent.note,
        "facts": {k: v for k, v in facts.items() if v is not None and v != ""},
    }


def _classes() -> list[dict[str, Any]]:
    """Every row under its class and then its kind. The class is the row's own declaration, never
    inferred."""
    from trid3nt.runtime.match import sources_with_coverage

    grouped: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for name, row in sources_with_coverage():
        by_kind = grouped.setdefault(str(row.data_class), {})
        by_kind.setdefault(str(row.kind), []).append(_data_entry(name, row))
    return [
        {
            "name": data_class,
            "kinds": [{"name": kind, "rows": by_kind[kind]}
                      for kind in sorted(by_kind)],
        }
        for data_class, by_kind in sorted(grouped.items())
    ]


def _credentials() -> list[dict[str, Any]]:
    """Every credential a keyed row declares, once per name, with no key
    material: the keys form's one source of names."""
    from trid3nt.credentials.resolver import keyed_credentials

    return [{"name": name, "label": cred.label, "env_var": cred.env_var}
            for name, cred in sorted(keyed_credentials().items())]


def build_library_payload(*, use_cache: bool = True) -> dict[str, Any]:
    """The ``/api/library`` listing: every registered tool under its subsystem,
    every row under its class and kind, every credential a row declares.
    Read-only, and cached for the life of the process because the registries
    are filled at import."""
    from trid3nt.entries import CATALOGS
    from trid3nt.tools import TOOL_REGISTRY

    global _LIBRARY_CACHE
    if use_cache and _LIBRARY_CACHE is not None:
        return _LIBRARY_CACHE

    by_subsystem: dict[str, list[dict[str, Any]]] = {}
    for name in sorted(TOOL_REGISTRY.keys()):
        entry = TOOL_REGISTRY[name]
        by_subsystem.setdefault(_subsystem_of(entry), []).append(
            _tool_entry(name, entry))
    catalogs = {}
    for kind, rows in CATALOGS.items():
        catalog = []
        for name in sorted(rows):
            entry = rows[name]
            item = dict(_tool_entry(name, entry), kind=kind)
            by_subsystem.setdefault(_subsystem_of(entry), []).append(item)
            catalog.append(item)
        catalogs[kind] = catalog
    ordered = [s for s in _SUBSYSTEM_ORDER if s in by_subsystem]
    ordered += sorted(s for s in by_subsystem if s not in _SUBSYSTEM_ORDER)

    payload = {
        "generated_at": datetime.now(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
        "tool_count": len(TOOL_REGISTRY),
        "entry_count": sum(map(len, CATALOGS.values())),
        "catalogs": catalogs,
        "subsystems": [{"name": s, "tools": by_subsystem[s]} for s in ordered],
        "classes": _classes(),
        "credentials": _credentials(),
    }
    if use_cache:
        _LIBRARY_CACHE = payload
    return payload


def _classes_named_by(query: str) -> list[str]:
    """The data classes an ask names, best overlap first. Read against the class vocabulary through the tool index's own tokenizer, since a covered
    source carries no corpus phrasing."""
    from trid3nt.assist.retrieval import _STOPWORDS, _tokenize
    from trid3nt_contracts.coverage import DATA_CLASSES

    asked = {t for t in _tokenize(query) if t not in _STOPWORDS}
    if not asked:
        return []
    scored = [(len(asked & set(_tokenize(name))), name) for name in DATA_CLASSES]
    return [name for overlap, name in
            sorted((s for s in scored if s[0]), key=lambda s: (-s[0], s[1]))]


async def build_library_search(query: str, top_k: int = 10, kind: str = "") -> dict[str, Any]:
    """The ``/api/library/search`` hits: one ask over both facets. The rows of the
    classes the ask names come first, which is how a covered source is reached at
    all; the tools follow, ranked by the BM25 corpus the model routes on."""
    from trid3nt.tools import TOOL_REGISTRY

    if not isinstance(query, str) or not query.strip():
        return {"query": query if isinstance(query, str) else "", "hits": []}
    try:
        k = max(1, min(_SEARCH_TOP_K, int(top_k)))
    except (TypeError, ValueError):
        k = 10
    from trid3nt.entries import CATALOGS

    kinds = (kind,) if kind else ("tool", *CATALOGS)
    if any(scope != "tool" and scope not in CATALOGS for scope in kinds):
        raise HttpError(400, f"Unknown library search kind {kind!r}.")
    hits: list[dict[str, Any]] = []
    by_class = {cls["name"]: cls for cls in build_library_payload()["classes"]}
    if "source" in kinds:
        for class_name in _classes_named_by(query):
            for group in by_class.get(class_name, {}).get("kinds", ()):
                hits.extend(dict(row, kind="row", group=f"{class_name} / {group['name']}")
                            for row in group["rows"])
    from trid3nt.assist.retrieval import _get_entry_index, ranked_docs

    for scope in kinds:
        records = TOOL_REGISTRY if scope == "tool" else CATALOGS[scope]
        if scope == "tool":
            from trid3nt.assist.retrieval import _tokenize
            asked = set(_tokenize(query))
            scored = [(len(asked & set(_tokenize(name + " " + (entry.fn.__doc__ or "")))), name)
                      for name, entry in records.items()]
            ranked_rows = [(name, float(score)) for score, name in sorted(scored, key=lambda row: (-row[0], row[1]))
                           if score][:k]
        else:
            index = _get_entry_index(scope)
            ranked_rows = [(index.tool_names[at], score) for at, score in ranked_docs(query, index)[:k]]
        for name, score in ranked_rows:
            entry = records[name]
            hits.append(dict(_tool_entry(name, entry), kind=scope, group=_subsystem_of(entry),
                             score=score))

    return {"query": query, "hits": hits}


@failure("library listing failed")
async def _listing(_request: web.Request) -> web.Response:
    """``GET /api/library``: every registered tool under its subsystem and every
    row under its class and kind."""
    return json_reply(build_library_payload())


@failure("library search failed")
async def _search(request: web.Request) -> web.Response:
    """``GET /api/library/search?q=``: the ranked hits over the BM25 corpus the model routes on. An empty query answers with no hits, not the whole library."""
    return json_reply(
        await build_library_search(request.query.get("q", "").strip(), kind=request.query.get("kind", "")))


def add_routes(app: web.Application) -> None:
    """Register the library's two routes on the door's one app."""
    app.router.add_get("/api/library", _listing, allow_head=False)
    app.router.add_get("/api/library/search", _search, allow_head=False)
