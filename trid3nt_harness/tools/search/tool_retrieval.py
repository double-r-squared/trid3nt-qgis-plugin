"""Which subset of the tool catalog the model sees for a turn: CORE_FLOOR, UNION the
tools the model has called this Case, UNION for each step of the message its best match
and every tool within MATCH_MARGIN of it by embedding similarity, capped at the
TOOL_RETRIEVAL_K ceiling. Nothing here builds the index; a cold index or a fault FAILS
OPEN to the full registry, since dropping a tool is a silent break."""

from __future__ import annotations

import logging
import re
from typing import Any

from trid3nt.settings import setting
from trid3nt.tools import TOOL_REGISTRY, mounted_tool_names
from trid3nt.assist import retrieval

__all__ = [
    "retrieve_visible_tools",
    "retrieve_matched_tools",
    "ranked_docs",
    "doc_similarities",
    "split_steps",
    "CORE_FLOOR",
    "DEFAULT_K",
    "MAX_K",
]

logger = logging.getLogger("trid3nt_harness.tools.search.tool_retrieval")

#: The ceiling on the tools a turn's matches add, and the clamp on the TOOL_RETRIEVAL_K setting.
DEFAULT_K = 8
MAX_K = 200

# Search is the front door: a large, documented surface touched occasionally is ranked; a small one needed on most turns is enumerated.
# A browse TREE is refused: it multiplies wrong turns, each a full round trip, and grows dead ends faster than the corpus.

#: The always-visible floor: tools that must NEVER be retrieved out - the prerequisite primitives, the discovery escape hatch, cross-cutting actions.
#: No engine template (flooring one biases every turn), no publish tool (emission is automatic), no data source (found through find, called through fetch).
CORE_FLOOR: frozenset[str] = frozenset(
    {
        "find_sources",
        "fetch",
        "search_tools",
        "generate_chart",
    }
)


from trid3nt.assist.retrieval import doc_similarities, ranked_docs


#: Words that open an action phrase: an "and" followed by one joins two steps, not two nouns.
_STEP_VERBS = (
    "fetch|get|pull|download|load|find|search|show|map|plot|draw|chart|graph|display|compute|calculate|run|simulate|model|"
    "clip|mask|overlay|intersect|buffer|reproject|convert|export|extract|summari[sz]e|compare|generate|build|make|create|"
    "route|geocode|locate|estimate|derive|rank|count|measure|mosaic|merge|resample|classify"
)
_STEP_SPLIT = re.compile(
    rf"\s*(?:;|,?\s+and then\s+|,?\s+then\s+|,?\s+after that\s+|\s+and\s+(?=(?:{_STEP_VERBS})\b))\s*",
    re.IGNORECASE,
)


def split_steps(text: str) -> list[str]:
    """The message cut into its steps at "then", "and then", "after that", ";" and an "and" that joins two action phrases.

    No model reads it: a message with none of those is one step, and each step is ranked on its own."""
    parts = [p.strip(" ,.") for p in _STEP_SPLIT.split(text.strip())]
    steps = [p for p in parts if p]
    return steps or [text.strip()]


def _step_matches(step: str, index: Any, margin: float, minimum: float) -> list[tuple[str, float]]:
    """One step's tools: the best by similarity and every tool within ``margin`` of it, best RRF order first; none below ``minimum``.

    A tool with several documents (find has one per data class and source) counts at its best one."""
    sims = doc_similarities(step, index)
    if sims is None:
        return []
    best: dict[str, float] = {}
    for at, name in enumerate(index.tool_names):
        if sims[at] > best.get(name, -1.0):
            best[name] = sims[at]
    top = max(best.values())
    if top < minimum:
        return []
    kept = {name for name, sim in best.items() if sim >= top * (1.0 - margin)}
    ordered: list[str] = []
    for at, _score in ranked_docs(step, index):
        name = index.tool_names[at]
        if name in kept and name not in ordered:
            ordered.append(name)
    ordered += sorted(kept - set(ordered), key=lambda n: -best[n])
    return [(name, best[name]) for name in ordered]


def retrieve_matched_tools(user_text: str, k: int = DEFAULT_K) -> list[tuple[str, float]]:
    """The tools the message's steps match, as ``[(name, similarity)]``, at most ``k``.

    The steps' matches are taken in turn, one from each step per round, so a late step's best match is not crowded out by an early step's runners-up.
    ``[]`` on a cold index, no dense channel or no step above the minimum similarity; a fault raises."""
    if not isinstance(user_text, str) or not user_text.strip():
        return []
    index = retrieval._INDEX  # live module global; None until the orchestrator warms it
    if index is None or not getattr(index, "tool_names", None):
        return []  # cold -- never build on the hot path
    try:
        k = max(1, min(int(k), MAX_K))
    except (TypeError, ValueError):
        k = DEFAULT_K
    margin = float(setting("MATCH_MARGIN"))
    minimum = float(setting("MIN_MATCH_SIMILARITY"))
    per_step = [_step_matches(step, index, margin, minimum) for step in split_steps(user_text)]
    matched: list[tuple[str, float]] = []
    seen: set[str] = set()
    for rank in range(max((len(rows) for rows in per_step), default=0)):
        for rows in per_step:
            if rank < len(rows) and rows[rank][0] not in seen and len(matched) < k:
                seen.add(rows[rank][0])
                matched.append(rows[rank])
    return matched


def _full_registry_floor(floor: set[str]) -> set[str]:
    """The FAIL-OPEN result: every model-facing registered tool UNION the core floor.

    The FULL registry is populated first, because a coded tool registers only when its module is imported."""
    try:
        import trid3nt.tools  # noqa: F401 -- side-effect: registers the SDK's tools
        import trid3nt_harness  # noqa: F401 -- and the harness's own
    except Exception:  # noqa: BLE001 -- a degraded snapshot is still a HOT_SET superset
        logger.warning(
            "tool_retrieval: full-registry import failed on fail-open", exc_info=True
        )
    visible = set(TOOL_REGISTRY)
    return visible | floor


def retrieve_visible_tools(
    user_text: str,
    called: "set[str] | frozenset[str] | None",
    k: int = DEFAULT_K,
) -> set[str]:
    """The set of tool names to make visible for one turn: the floor, the tools ``called`` this Case, and what the message's steps match.

    ``k`` is the ceiling on the matches, clamped to ``[1, MAX_K]``, never a fill. A message that matches nothing gets the floor
    and the called tools, with ``search_tools`` to reach the rest; a cold index or a fault gets the full registry."""
    # A MOUNTED tool joins the floor while its session is open: no ranking channel can surface it.
    floor = set(CORE_FLOOR) | (set(mounted_tool_names()) & set(TOOL_REGISTRY))
    if called:
        floor |= set(called) & set(TOOL_REGISTRY)

    if not isinstance(user_text, str) or not user_text.strip():
        return floor

    index = retrieval._INDEX
    if index is None or not getattr(index, "tool_names", None) or index.dense_matrix is None:
        logger.info("tool_retrieval: no dense index; FAIL-OPEN to full registry")
        return _full_registry_floor(floor)
    try:
        matched = retrieve_matched_tools(user_text, k)
    except Exception:  # noqa: BLE001 -- fail open, never break dispatch
        logger.warning("tool_retrieval: matching failed; FAIL-OPEN to full registry", exc_info=True)
        return _full_registry_floor(floor)
    return floor | {name for name, _sim in matched if name in TOOL_REGISTRY}
