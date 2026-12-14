"""Tool discovery over the shared SDK retrieval index."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Literal

import yaml
import trid3nt
from trid3nt_contracts.tool_registry import AtomicToolMetadata
from trid3nt.entries import CATALOGS
from trid3nt.tools import TOOL_REGISTRY, register_tool
from trid3nt.assist import retrieval
from trid3nt.assist.retrieval import (
    SearchToolsError, _DiscoverIndex, _assemble, _document, _read_corpus_yaml,
    _match_synthetic_queries, _get_entry_index,
)

logger = logging.getLogger(__name__)
_INDEX_LOCK = threading.Lock()

def _compose_corpus_from_tree() -> dict[str, list[str]]:
    """Load queries by tool, entry or data class from the adjacent corpus files."""
    harness_dir = Path(__file__).resolve().parents[3]
    from trid3nt.templates import queries
    # The tool tree spans both packages; sorting by the package-relative path keeps one merge order.
    roots = (Path(trid3nt.__file__).resolve().parent, harness_dir)
    composed: dict[str, list[str]] = {}
    for sub in ("assist", "tools", "sources", "mesh", "solver", "routines"):
        found = [(cpath.relative_to(root), cpath) for root in roots if (root / sub).is_dir()
                 for cpath in (root / sub).rglob("corpus.yaml")]
        for _, cpath in sorted(found):
            if sub == "sources":
                data = yaml.safe_load(cpath.read_text()) or {}
                if data.get("id"):
                    text = [*(data.get("intents") or []), *(data.get("search_intents") or [])]
                    if text:
                        composed[str(data["id"])] = text
                else:
                    composed.update(_read_corpus_yaml(cpath))
                continue
            composed.update(_read_corpus_yaml(cpath))
    composed.update(_read_corpus_yaml(roots[0] / "qgis_corpus.yaml"))
    composed.update(queries())
    residual = harness_dir / "tools" / "tool_query_corpus.yaml"
    composed.update(_read_corpus_yaml(residual))
    return composed


def _load_corpus(path: Path | None = None) -> dict[str, list[str]]:
    """The example-query corpus keyed by tool name: the composed tree by default,
    or the single file an explicit ``path`` or the env override pins."""
    if path is not None:
        return _read_corpus_yaml(path)
    env_path = os.environ.get("TRID3NT_TOOL_CORPUS_YAML")
    if env_path:
        return _read_corpus_yaml(Path(env_path).expanduser().resolve())
    return _compose_corpus_from_tree()


#: Default sentence-transformers model id; env-overridable for an experiment
#: without a code change.
def _build_index(
    corpus_path: Path | None = None,
    registry_snapshot: dict[str, Any] | None = None,
) -> _DiscoverIndex:
    """The BM25 + dense index over the registry and the composed corpus."""
    from trid3nt_contracts.coverage import DATA_CLASSES
    from trid3nt_harness.tools.search.find_sources.find_sources import FIND_SOURCES

    snapshot = registry_snapshot if registry_snapshot is not None else dict(TOOL_REGISTRY)
    corpus = _load_corpus(corpus_path)
    # A data source is reached through find then fetch, never ranked as a tool: each source leaves the index as itself and
    # comes back as a document named find, so a message about its data ranks the door and spends one slot.
    sources = CATALOGS["source"]

    tool_names: list[str] = []
    descriptions: list[str] = []
    synthetic_queries: list[list[str]] = []
    documents: list[str] = []

    for name in sorted(snapshot.keys()):
        entry = snapshot[name]
        if name in sources or any(name in CATALOGS[kind] for kind in ("template", "routine", "qgis")):
            continue
        snippet, qs, body = _document(name, entry, corpus)
        tool_names.append(name)
        descriptions.append(snippet)
        synthetic_queries.append(qs)
        documents.append(body)

    # A DATA CLASS and a SOURCE index as their OWN documents routing to the door: one class's (or one source's) phrasings ranked
    # against their own length, never the whole vocabulary folded into a single document BM25's length normalization then dilutes.
    if FIND_SOURCES in tool_names:
        at = tool_names.index(FIND_SOURCES)
        for cls in sorted(key for key in corpus if key in DATA_CLASSES):
            queries = list(corpus[cls])
            tool_names.append(FIND_SOURCES)
            descriptions.append(descriptions[at])
            synthetic_queries.append(queries)
            documents.append("\n".join([cls.replace("_", " "), *queries]))
        for name in sorted(sources):
            _snippet, qs, body = _document(name, sources[name], corpus)
            tool_names.append(FIND_SOURCES)
            descriptions.append(descriptions[at])
            synthetic_queries.append(qs)
            documents.append(body)

    return _assemble(tool_names, descriptions, synthetic_queries, documents)


def _get_index() -> _DiscoverIndex:
    """Return the lazy-built tool index."""
    if retrieval._INDEX is not None:
        return retrieval._INDEX
    with _INDEX_LOCK:
        if retrieval._INDEX is None:
            retrieval._INDEX = _build_index()
    return retrieval._INDEX


def _reset_index_for_tests() -> None:
    with _INDEX_LOCK:
        retrieval._INDEX = None
    retrieval._reset_index_for_tests()


_SEARCH_TOOLS_METADATA = AtomicToolMetadata(
    name="search_tools",
    ttl_class="live-no-cache",
    source_class=None,
)


def _processing_requirement(name: str) -> dict[str, Any]:
    from trid3nt.assist.inventory import node

    step = node(name, "qgis")
    if step is None:
        return {"available": False}
    return {"available": step.available, **({} if step.available else {"why_not": step.why_not})}


@register_tool(
    _SEARCH_TOOLS_METADATA,

)
async def search_tools(
    query: str,
    top_k: int = 5,
    kind: Literal["tool", "source", "template", "routine", "qgis"] = "tool",
    upstream: dict | None = None,
    destination: dict | None = None,
    **_extra_ignored: Any,
) -> dict[str, Any]:
    """When your next step needs a tool you do not have, search for that step in a few words.

    ROUTING: a step with no tool in hand - "flood zones", "hurricane wind
    probabilities", "refine the mesh" - where a narrow shortlist beats scanning the
    whole surface. Search one step at a time. NOT for enumerating every tool (the
    registry is the inventory) and NOT to dispatch a run.

    `query` is required and non-empty; `top_k` is clamped to [1, 25]. A degenerate
    empty query returns an empty result rather than raising.

    Set kind to template, routine, qgis or source to search that entry catalog.
    For place and coverage aware source choices, use find_sources.
    Filter routines by upstream and destination kinds with form, classes and geometry.

    Returns results with tool_name for tools or entry and kind for catalog entries.
    `score` is rank-derived, so only its ORDERING is meaningful - higher is more
    relevant, but the number is not a probability. `matched_queries` are the corpus
    phrasings that overlapped the ask, there to confirm the routing made sense.
    """
    if not isinstance(query, str):
        return {"results": []}
    query_clean = query.strip()
    if not query_clean:
        return {"results": []}

    try:
        k = int(top_k)
    except (TypeError, ValueError):
        k = 5
    k = max(1, min(25, k))

    from trid3nt.assist.retrieval import ranked_docs

    if kind not in ("tool", *CATALOGS):
        raise SearchToolsError("Choose tool, source, template, routine or qgis.")
    index = _get_index() if kind == "tool" else _get_entry_index(kind)
    if not index.tool_names:
        return {"results": []}
    fused = ranked_docs(query_clean, index)
    if not fused:
        return {"results": []}

    allowed = None
    if upstream is not None or destination is not None:
        from trid3nt.assist.connections import Need, candidates, declared_port

        if kind not in {"routine", "qgis"}:
            raise SearchToolsError("Kind constraints apply to operation catalogs.")
        try:
            have = declared_port(upstream) if upstream is not None else None
            want = declared_port(destination) if destination is not None else None
        except (TypeError, ValueError) as error:
            raise SearchToolsError(str(error)) from error
        found = candidates(Need(want, have))
        allowed = {chain[0].id for chain in found if len(chain) == 1} if have is not None \
            else {chain[-1].id for chain in found}
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, score in fused:
        if len(results) >= k:
            break
        tool_name = index.tool_names[idx]
        if tool_name in seen or (allowed is not None and tool_name not in allowed):
            continue
        seen.add(tool_name)
        snippet = index.descriptions[idx]
        matched = _match_synthetic_queries(query_clean, index.synthetic_queries[idx])
        results.append(
            {
                **({"tool_name": tool_name} if kind == "tool" else {"entry": tool_name, "kind": kind}),
                "score": round(float(score), 6),
                "description_snippet": snippet,
                "matched_queries": matched,
                **(_processing_requirement(tool_name) if kind == "qgis" else {}),
            }
        )

    logger.info(
        "search_tools query=%r top_k=%d backend=%s results=%s",
        query_clean[:80],
        k,
        index.backend_name,
        [r.get("tool_name") or r["entry"] for r in results],
    )
    return {"results": results}
