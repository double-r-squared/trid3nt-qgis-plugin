"""Indexes and hybrid ranking shared by SDK discovery and the harness."""

from __future__ import annotations

import difflib
import functools
import hashlib
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

import yaml
import trid3nt
from trid3nt.entries import CATALOGS

logger = logging.getLogger(__name__)

class SearchToolsError(RuntimeError):
    """Base class for search_tools failures."""

    error_code: str = "SEARCH_TOOLS_ERROR"
    retryable: bool = False


class CorpusFormatError(SearchToolsError):
    """A corpus YAML entry under a tool key is not a string - almost always an
    unquoted phrasing containing a colon, which parses as a one-key dict. REFUSED
    rather than dropped: a dropped phrasing vanishes from retrieval silently."""

    error_code: str = "CORPUS_FORMAT_ERROR"
    retryable: bool = False

    def __init__(self, path: Path, tool: str, entry: object) -> None:
        super().__init__(
            f"non-string corpus entry in {path}: tool {tool!r} has entry "
            f"{entry!r} ({type(entry).__name__}) -- likely an unquoted "
            "phrasing containing a colon; quote it as a YAML string"
        )
        self.path = path
        self.tool = tool
        self.entry = entry


_INDEX_LOCK = threading.Lock()
_INDEX: "_DiscoverIndex | None" = None
_SOURCE_INDEX: "_DiscoverIndex | None" = None
_ENTRY_INDEXES: dict[str, "_DiscoverIndex"] = {}


class _DiscoverIndex:
    """In-memory hybrid retrieval index.

    Every per-tool list is PARALLEL to ``tool_names``; ``dense_encode_fn`` must match the modality ``dense_matrix`` was built with,
    and ``bm25`` or ``dense_matrix`` may each be ``None``. A document owns several dense rows (its head, then one per phrasing):
    ``dense_owner[row]`` is the document a row belongs to, and a document's similarity is its best row's."""

    def __init__(
        self,
        tool_names: list[str],
        descriptions: list[str],
        synthetic_queries: list[list[str]],
        corpus_tokens: list[list[str]],
        bm25: Any,
        dense_matrix: Any,
        dense_encode_fn: Any,
        backend_name: str | None,
        vocabulary: frozenset[str] = frozenset(),
        dense_owner: "list[int] | None" = None,
    ) -> None:
        self.tool_names = tool_names
        self.descriptions = descriptions
        self.synthetic_queries = synthetic_queries
        self.corpus_tokens = corpus_tokens
        self.bm25 = bm25
        self.dense_matrix = dense_matrix
        self.dense_owner = dense_owner
        self.dense_encode_fn = dense_encode_fn
        self.backend_name = backend_name
        self.vocabulary = vocabulary


_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _tokenize(text: str) -> list[str]:
    """Lowercasing tokenizer for BM25. Splits on any non-alphanumeric character but
    KEEPS underscores, so a tool name referenced verbatim survives as one token."""
    if not isinstance(text, str):
        return []
    return [tok.lower() for tok in _TOKEN_RE.findall(text)]


# Typo expansion, model-free (difflib): at QUERY time an out-of-vocabulary token gets up to two close vocabulary matches APPENDED, never replacing,
# so a misspelt word cannot miss the tool and the raw prompt is untouched. Installed on the built index's slots so every consumer inherits it.

#: Minimum token length eligible for fuzzy correction; a short token is too
#: ambiguous to correct toward anything in particular.
_TYPO_MIN_TOKEN_LEN = 4
#: Maximum vocabulary matches appended per out-of-vocab token.
_TYPO_MAX_MATCHES = 2
#: difflib.SequenceMatcher ratio cutoff (inclusive).
_TYPO_CUTOFF = 0.8


@functools.lru_cache(maxsize=4096)
def _close_vocab_matches(token: str, vocabulary: frozenset) -> tuple[str, ...]:
    """Fuzzy vocabulary corrections for ONE query token, most similar first, or ``()``
    when it is already in vocabulary, too short, or numeric. The vocabulary is SORTED first, so iteration order never matters."""
    # The vocabulary frozenset is part of the lru_cache key and frozensets hash by
    # content, so a rebuild with a changed corpus keys fresh entries on its own
    # while a rebuild with identical content reuses them.
    if len(token) < _TYPO_MIN_TOKEN_LEN:
        return ()
    if token.isdigit():
        return ()
    if token in vocabulary:
        return ()
    return tuple(
        difflib.get_close_matches(
            token, sorted(vocabulary), n=_TYPO_MAX_MATCHES, cutoff=_TYPO_CUTOFF
        )
    )


def _expand_query_tokens(
    tokens: list[str], vocabulary: frozenset
) -> list[str]:
    """``tokens`` with fuzzy corrections APPENDED, never replaced: the originals keep
    their order and multiplicity at the head, and each distinct correction is appended at most once."""
    if not vocabulary:
        return list(tokens)
    expanded = list(tokens)
    seen = set(expanded)
    for tok in tokens:
        for match in _close_vocab_matches(tok, vocabulary):
            if match not in seen:
                expanded.append(match)
                seen.add(match)
    return expanded


class _TypoTolerantBM25:
    """Proxy over ``BM25Okapi`` that typo-expands query tokens in ``get_scores``; the corpus is fed to the wrapped BM25 BEFORE the proxy exists."""

    def __init__(self, bm25: Any, vocabulary: frozenset) -> None:
        self._bm25 = bm25
        self._vocabulary = vocabulary

    def get_scores(self, query_tokens: list[str]) -> Any:
        return self._bm25.get_scores(
            _expand_query_tokens(list(query_tokens), self._vocabulary)
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._bm25, name)


def _wrap_hashed_encode_with_expansion(encode_fn: Any, vocabulary: frozenset) -> Any:
    """Query-side typo expansion for the HASHED fallback ONLY, which is as typo-blind as
    BM25; a real embedding backend is subword-tolerant and must NEVER be handed a synthetic token join."""

    def _encode_expanded(texts: list[str]) -> Any:
        return encode_fn(
            [" ".join(_expand_query_tokens(_tokenize(t), vocabulary)) for t in texts]
        )

    return _encode_expanded


def _short_description(docstring: str | None) -> str:
    """A short snippet for the result payload: the first paragraph, capped near
    240 chars, empty when there is no docstring."""
    if not docstring:
        return ""
    text = docstring.strip()
    parts = text.split("\n\n", 1)
    head = parts[0].strip().replace("\n", " ")
    head = re.sub(r"\s+", " ", head)
    if len(head) > 240:
        head = head[:237] + "..."
    return head


def _read_corpus_yaml(p: Path) -> dict[str, list[str]]:
    """One corpus YAML file as ``{tool: [queries]}``; a MISSING file yields ``{}``, a non-string entry raises ``CorpusFormatError``."""
    if not p.exists():
        return {}
    try:
        with p.open() as fh:
            data = yaml.safe_load(fh) or {}
    except Exception:  # noqa: BLE001 -- best-effort corpus read
        logger.warning("failed to parse corpus YAML at %s", p)
        return {}
    if not isinstance(data, dict):
        return {}
    parsed: dict[str, list[str]] = {}
    for k, v in data.items():
        tool = str(k)
        queries: list[str] = []
        for q in v or []:
            if not isinstance(q, str):
                raise CorpusFormatError(p, tool, q)
            queries.append(q)
        parsed[tool] = queries
    return parsed


def _compose_corpus_from_tree() -> dict[str, list[str]]:
    from trid3nt.templates import queries

    root = Path(trid3nt.__file__).resolve().parent
    composed: dict[str, list[str]] = {}
    for sub in ("assist", "tools", "sources", "mesh", "solver", "routines"):
        for path in sorted((root / sub).rglob("corpus.yaml")):
            if sub == "sources":
                data = yaml.safe_load(path.read_text()) or {}
                if data.get("id"):
                    text = [*(data.get("intents") or []), *(data.get("search_intents") or [])]
                    if text:
                        composed[str(data["id"])] = text
                    continue
            composed.update(_read_corpus_yaml(path))
    composed.update(_read_corpus_yaml(root / "qgis_corpus.yaml"))
    composed.update(queries())
    return composed


def _load_corpus(path: Path | None = None) -> dict[str, list[str]]:
    if path is not None:
        return _read_corpus_yaml(path)
    env_path = os.environ.get("TRID3NT_TOOL_CORPUS_YAML")
    return _read_corpus_yaml(Path(env_path).expanduser().resolve()) if env_path else _compose_corpus_from_tree()


_DEFAULT_SENTENCE_TRANSFORMERS_MODEL = "all-MiniLM-L6-v2"


@functools.lru_cache(maxsize=1)
def _sentence_transformer(model_id: str):
    from sentence_transformers import SentenceTransformer

    logger.info("loading sentence-transformers model %r", model_id)
    return SentenceTransformer(model_id, device="cpu")


def _try_sentence_transformers_backend() -> tuple[Any, Any, str] | None:
    """``(encode_fn, np_module, backend_name)``, or ``None`` when the library is absent; the model LOAD is deferred to the first encode.

    The model loads on the CPU: the GPU belongs to the local LLM, and a retrieval encode that finds it full would disable the dense channel."""
    try:
        import sentence_transformers  # noqa: F401
        import numpy as np
    except Exception:
        return None

    model_id = os.environ.get("TRID3NT_EMBEDDING_MODEL", _DEFAULT_SENTENCE_TRANSFORMERS_MODEL)

    def _encode(texts: list[str]) -> Any:
        model = _sentence_transformer(model_id)
        emb = model.encode(texts, convert_to_numpy=True, normalize_embeddings=True)
        return np.asarray(emb, dtype="float32")

    return _encode, np, "sentence_transformers"


def _try_hashed_backend() -> tuple[Any, Any, str] | None:
    """Final-fallback dense backend: hashed token-count vectors, LEXICAL ONLY (keeps the fusion path live, adds no semantics)."""
    try:
        import numpy as _np
    except Exception:
        return None

    DIM = 256

    def _encode(texts: list[str]) -> Any:
        out = _np.zeros((len(texts), DIM), dtype="float32")
        for i, text in enumerate(texts):
            for tok in _tokenize(text):
                h = int.from_bytes(hashlib.blake2s(tok.encode("utf-8"), digest_size=4).digest(), "big")
                out[i, h % DIM] += 1.0
        norms = _np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0.0] = 1.0
        return out / norms

    return _encode, _np, "hashed"


def _select_dense_backend() -> tuple[Any, Any, str] | None:
    """Pick the best-available dense backend, in priority order."""
    for builder in (
        _try_sentence_transformers_backend,
        _try_hashed_backend,
    ):
        try:
            picked = builder()
        except Exception as exc:  # noqa: BLE001 -- backend probe is best-effort
            logger.debug("dense-backend probe %s raised: %s", builder.__name__, exc)
            picked = None
        if picked is not None:
            logger.info("search_tools dense backend = %s", picked[2])
            return picked
    return None


def _document(name: str, entry: Any, corpus: dict[str, list[str]]
              ) -> tuple[str, list[str], str]:
    """One tool's index entry as (payload snippet, phrasings, indexed body).

    ROUTING FRONT BLOCK ONLY for the snippet: the text an author wrote to win retrieval. A generated body - the keyword sheet,
    a need row's sentence - describes a slot the MATCH fills, so its words are not the tool's routing words."""
    doc = (getattr(entry.fn, "routing_doc", None)
           or getattr(entry.fn, "__doc__", "") or "")
    # The FULL docstring feeds BM25 and dense - a much richer signal than the
    # first paragraph - while the short snippet is what the payload returns.
    full_doc = " ".join((doc or "").split())
    qs = corpus.get(name, [])
    # The name is DOUBLED to bias BM25 toward an exact-name hit, which is
    # cheaper than per-field weighting rank_bm25 does not offer.
    body = "\n".join(p for p in [name, name, full_doc, *qs] if p)
    return _short_description(doc), list(qs), body


def _assemble(names: list[str], descriptions: list[str],
              synthetic_queries: list[list[str]], documents: list[str]
              ) -> _DiscoverIndex:
    """The BM25 + dense index over parallel per-document lists."""
    corpus_tokens = [_tokenize(body) for body in documents]
    # The typo-expansion vocabulary REUSES the tokens the index already produced
    # rather than re-deriving them. Frozen per build, and the correction cache keys
    # on this object, so a rebuild with new content invalidates cleanly.
    vocabulary: frozenset[str] = frozenset(
        tok for toks in corpus_tokens for tok in toks
    )

    bm25 = None
    try:
        from rank_bm25 import BM25Okapi  # type: ignore[import-not-found]

        if corpus_tokens:
            # The proxy expands QUERY tokens only: the corpus is already tokenized
            # inside the wrapped BM25Okapi.
            bm25 = _TypoTolerantBM25(BM25Okapi(corpus_tokens), vocabulary)
    except Exception as exc:  # noqa: BLE001 -- non-fatal
        logger.warning("rank_bm25 unavailable; BM25 path disabled (%s)", exc)
        bm25 = None

    dense_matrix = None
    dense_encode_fn = None
    dense_owner: list[int] | None = None
    backend_name = None
    backend = _select_dense_backend()
    if backend is not None and documents:
        encode_fn, _np, backend_name = backend
        try:
            # The encoder reads only the first 256 tokens, which a document's name and docstring fill before its phrasings
            # begin; so a document's rows are its head and each phrasing alone, never the whole body.
            texts: list[str] = []
            dense_owner = []
            for at, name in enumerate(names):
                for text in (f"{name.replace('_', ' ')}. {descriptions[at]}", *synthetic_queries[at]):
                    texts.append(text)
                    dense_owner.append(at)
            unique = sorted(set(texts))
            encoded = dict(zip(unique, encode_fn(unique)))
            dense_matrix = _np.stack([encoded[t] for t in texts])
            dense_encode_fn = encode_fn
            if backend_name == "hashed":
                # Typo-expand queries for the lexical hashed fallback ONLY: the
                # matrix above was built from the RAW documents, and a real
                # embedding backend keeps the raw query text unchanged.
                dense_encode_fn = _wrap_hashed_encode_with_expansion(
                    encode_fn, vocabulary
                )
        except Exception as exc:  # noqa: BLE001 -- non-fatal
            logger.warning(
                "dense backend %r failed at index-build time (%s); disabling dense path",
                backend_name,
                exc,
            )
            dense_matrix = None
            dense_encode_fn = None
            dense_owner = None
            backend_name = None

    logger.info(
        "search_tools index built: %d documents, bm25=%s, dense=%s",
        len(names),
        bm25 is not None,
        backend_name,
    )

    return _DiscoverIndex(
        tool_names=names,
        descriptions=descriptions,
        synthetic_queries=synthetic_queries,
        corpus_tokens=corpus_tokens,
        bm25=bm25,
        dense_matrix=dense_matrix,
        dense_encode_fn=dense_encode_fn,
        backend_name=backend_name,
        vocabulary=vocabulary,
        dense_owner=dense_owner,
    )


def _build_entry_index(
    kind: str, corpus_path: Path | None = None, registry_snapshot: dict[str, Any] | None = None,
) -> _DiscoverIndex:
    catalog = CATALOGS[kind]
    snapshot = catalog if registry_snapshot is None else registry_snapshot
    corpus = _load_corpus(corpus_path)
    names, descriptions, queries, documents = [], [], [], []
    for name in sorted(set(catalog) & set(snapshot)):
        snippet, examples, body = _document(name, snapshot[name], corpus)
        names.append(name)
        descriptions.append(snippet)
        queries.append(examples)
        documents.append(body)
    return _assemble(names, descriptions, queries, documents)


def _build_source_index(corpus_path=None, registry_snapshot=None) -> _DiscoverIndex:
    return _build_entry_index("source", corpus_path, registry_snapshot)


def _get_entry_index(kind: str) -> _DiscoverIndex:
    if kind == "source":
        return _get_source_index()
    with _INDEX_LOCK:
        if kind not in _ENTRY_INDEXES:
            _ENTRY_INDEXES[kind] = _build_entry_index(kind)
        return _ENTRY_INDEXES[kind]



def _get_source_index() -> _DiscoverIndex:
    """Return the lazy-built source index, building once under the same lock."""
    global _SOURCE_INDEX
    if _SOURCE_INDEX is not None:
        return _SOURCE_INDEX
    with _INDEX_LOCK:
        if _SOURCE_INDEX is None:
            _SOURCE_INDEX = _build_source_index()
    return _SOURCE_INDEX


def _reset_index_for_tests() -> None:
    global _SOURCE_INDEX
    with _INDEX_LOCK:
        _SOURCE_INDEX = None
        _ENTRY_INDEXES.clear()
    _close_vocab_matches.cache_clear()


def rank_entries(kind: str, query: str) -> list[str]:
    index = _get_entry_index(kind)
    return [index.tool_names[at] for at, _ in ranked_docs(query, index)]


def _reciprocal_rank_fusion(
    rankings: list[list[int]],
    *,
    k: int = 60,
) -> list[tuple[int, float]]:
    """Reciprocal Rank Fusion of N rank lists of doc indices, returning ``[(doc_index,
    fused_score), ...]`` descending. Rank-aware, not score-aware: an absent doc contributes 0."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, idx in enumerate(ranking, start=1):
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank)
    out = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    return out


# Lexical-champion reinforcement: plain RRF buries a tool's best exact-lexical match beneath tools that rank mid on both channels,
# so the BM25 champion earns ONE extra reciprocal-rank term on the same 1/(k+rank) scale; bounded and deterministic.


def _lexical_reinforcement(
    fused: list[tuple[int, float]],
    bm25_ranking: list[int],
    *,
    k: int = 60,
) -> list[tuple[int, float]]:
    """Re-rank ``fused`` after the BM25 champion's one ``1.0 / (k + 1)`` bonus.
    Returns a NEW list; the input comes back unchanged with no BM25 ranking."""
    if not bm25_ranking:
        return fused
    champion = bm25_ranking[0]
    bonus = 1.0 / (k + 1)
    rescored = [(doc, score + (bonus if doc == champion else 0.0)) for doc, score in fused]
    rescored.sort(key=lambda pair: pair[1], reverse=True)
    return rescored


def _match_synthetic_queries(
    query: str, synthetic_queries: list[str], limit: int = 3
) -> list[str]:
    """Up to ``limit`` corpus phrasings sharing the most content tokens with ``query``.
    Purely lexical, and returned so the caller can see WHY a tool surfaced."""
    if not synthetic_queries:
        return []
    q_tokens = set(_tokenize(query)) - _STOPWORDS
    if not q_tokens:
        return synthetic_queries[:limit]
    scored: list[tuple[int, str]] = []
    for sq in synthetic_queries:
        sq_tokens = set(_tokenize(sq)) - _STOPWORDS
        overlap = len(q_tokens & sq_tokens)
        if overlap > 0:
            scored.append((overlap, sq))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [sq for _, sq in scored[:limit]]


#: Generic operator/shape tokens in many utility tool names that the LLM uses descriptively; skipped by the name-substring ranker
#: so "flood zone polygons" does not over-boost a polygon-named utility over the data-intent target.
_NAME_RANKER_GENERICS: set[str] = {
    "polygon",
    "polygons",
    # Bare domain nouns are routed by the content channels; name-channel RRF terms would make name-bearing tools unbeatable for analytical asks.
    "building",
    "buildings",
    "flood",
    "depth",
    "layer",
    "layers",
    "statistics",
    "population",
    "zone",
    "zones",
    "raster",
    "vector",
    "clip",
    "compute",
    "run",
    "fetch",
    "extract",
    "publish",
    "aggregate",
    "lookup",
    "geocode",
    "discover",
    "wait",
    "process",
    "model",  # too common -- present in many *_model_* names
}


_STOPWORDS: set[str] = {
    "the",
    "a",
    "an",
    "for",
    "in",
    "on",
    "to",
    "of",
    "and",
    "or",
    "is",
    "are",
    "i",
    "me",
    "my",
    "we",
    "show",
    "give",
    "fetch",
    "get",
    "pull",
    "want",
    "need",
    "data",
    # Demonstratives carry no routing signal, and the name channel stems a trailing "s" ("this" -> "thi") and would match any tool name containing it.
    "this",
    "that",
    "these",
    "those",
}


def doc_similarities(query_clean: str, index: Any) -> "list[float] | None":
    """The cosine similarity of the query to every document of the index (its best row's), or ``None`` with no dense channel.

    The dense matrix and the query vector are both normalized, so the product IS the cosine: the confidence a match is cut on."""
    # A positive allowlist of CPU-local backends excludes any future network-backed one by default; a per-query network encode would be hot-path I/O.
    if (
        index.dense_matrix is None
        or index.dense_encode_fn is None
        or getattr(index, "backend_name", None)
        not in ("sentence_transformers", "hashed", None)
    ):
        return None
    try:
        import numpy as _np

        q_vec = index.dense_encode_fn([query_clean])
        qn = _np.linalg.norm(q_vec, axis=1, keepdims=True)
        qn[qn == 0.0] = 1.0
        q_vec = q_vec / qn
        rows = index.dense_matrix @ q_vec[0]
        owner = getattr(index, "dense_owner", None)
        if owner is None:
            return [float(v) for v in rows]
        best = _np.full(len(index.tool_names), -1.0, dtype="float32")
        _np.maximum.at(best, _np.asarray(owner), rows)
        return [float(v) for v in best]
    except Exception:  # noqa: BLE001
        logger.warning("tool_retrieval: dense channel failed", exc_info=True)
        return None


def _build_channel_rankings(
    query_clean: str, index: Any
) -> tuple[list[list[int]], list[int]]:
    """The three sync ranking channels over the CACHED index, as rank lists of tool
    indices. Pure CPU; NEVER builds the index. The BM25 rank list is returned separately for the lexical reinforcement."""
    rankings: list[list[int]] = []
    bm25_ranking: list[int] = []

    if index.bm25 is not None:
        q_tokens = _tokenize(query_clean)
        if q_tokens:
            try:
                raw = index.bm25.get_scores(q_tokens)
                order = sorted(range(len(raw)), key=lambda i: float(raw[i]), reverse=True)
                bm25_ranking = [i for i in order if float(raw[i]) > 0.0]
                if bm25_ranking:
                    rankings.append(bm25_ranking)
            except Exception:  # noqa: BLE001 -- drop the channel, keep the others
                logger.warning("tool_retrieval: BM25 channel failed", exc_info=True)
                bm25_ranking = []

    sims = doc_similarities(query_clean, index)
    if sims is not None:
        dense_ranking = sorted(range(len(sims)), key=lambda i: sims[i], reverse=True)
        if dense_ranking:
            rankings.append(dense_ranking)

    q_content = [
        t for t in _tokenize(query_clean)
        if t not in _STOPWORDS and t not in _NAME_RANKER_GENERICS
    ]
    if q_content:
        scored: list[tuple[int, int]] = []
        for i, name in enumerate(index.tool_names):
            name_low = name.lower()
            hits = sum(1 for t in q_content if t in name_low)
            stem_hits = 0
            for t in q_content:
                stem = t
                for suf in ("ing", "ed", "s"):
                    if stem.endswith(suf) and len(stem) > len(suf) + 2:
                        stem = stem[: -len(suf)]
                        break
                if stem != t and stem in name_low:
                    stem_hits += 1
            total = hits + stem_hits
            if total > 0:
                scored.append((total, i))
        scored.sort(key=lambda p: p[0], reverse=True)
        name_ranking = [i for _, i in scored]
        if name_ranking:
            rankings.append(name_ranking)

    if not rankings:
        # A substring fallback over tool names, so the routing still produces
        # something when no channel ranked.
        substr = [
            i for i, name in enumerate(index.tool_names)
            if query_clean.lower() in name.lower()
        ]
        if substr:
            rankings = [substr]
    return rankings, bm25_ranking


def ranked_docs(query_clean: str, index: Any) -> list[tuple[int, float]]:
    """THE ranking: the channels fused by RRF, then the lexical champion's bonus, as
    ``[(doc_index, score)]`` descending over the CACHED index. ``[]`` when no
    channel ranked."""
    rankings, bm25_ranking = _build_channel_rankings(query_clean, index)
    if not rankings:
        return []
    return _lexical_reinforcement(
        _reciprocal_rank_fusion(rankings, k=60), bm25_ranking, k=60)


