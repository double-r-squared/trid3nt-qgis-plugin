"""Ranked discovery across the SDK's entry and keyword catalogs."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from trid3nt.errors import DeclarationError
from .retrieval import _get_entry_index, _match_synthetic_queries, ranked_docs


def _place_sync(value: Any):
    from .place import _place

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_place(value))
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(_place(value))).result()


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


def search(kind: str, query: str, *, context: dict[str, Any] | None = None, limit: int = 8) -> list[dict[str, Any]]:
    """Return ranked entries in one kind, optionally scoped by place, time, module or input port."""
    context = context or {}
    if kind not in {"source", "templates", "algorithms", "settings", "keywords"}:
        raise DeclarationError("Choose source, templates, algorithms, settings or keywords.", error_code="SEARCH_KIND")
    if not isinstance(query, str) or not query.strip():
        return []
    if type(limit) is not int or limit < 1:
        raise DeclarationError("Search limit must be a positive integer.", error_code="SEARCH_LIMIT")
    if kind == "source":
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
        if kind == "algorithms" and "on" in context:
            from trid3nt.assist.connections import Need, candidates, link_port
            from trid3nt.assist.ports import Port
            from trid3nt.inputs.chain import Link
            on = context["on"]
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
    return [{"k": k, **row} for k, row in enumerate(found[:limit], 1)]
