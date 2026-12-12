"""Source-spec loader: schema validation, co-located corpus pickup, tree walk.

``<publisher>/**/record.yaml`` validates into a :class:`SourceSpec` keyed by name; a row without
inline ``corpus`` phrasings has them lifted from the sibling ``corpus.yaml``."""

from __future__ import annotations

import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import ValidationError

from trid3nt_contracts.coverage import PER_RECORD
from trid3nt_contracts.source_spec import SourceSpec

from ..declared import source_name

logger = logging.getLogger(
    "trid3nt.sources._router.spec"
)

__all__ = [
    "SpecLoadError",
    "load_spec",
    "load_spec_from_path",
    "compose_specs_from_tree",
    "record_shape",
    "served_frames",
]


class SpecLoadError(ValueError):
    """A ``record.yaml`` failed to parse or validate against ``SourceSpec``."""


def _fetchers_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _read_sibling_corpus(record_path: Path) -> dict:
    corpus_path = record_path.parent / "corpus.yaml"
    try:
        data = yaml.safe_load(corpus_path.read_text()) or {}
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise SpecLoadError(f"{corpus_path}: corpus must be a mapping")
    return data


def served_frames() -> frozenset[str]:
    """The vertical frames an offset is measured between, lower-cased."""
    from trid3nt.inputs.datum_offset import served_frames as served

    return frozenset(served())


@lru_cache(maxsize=None)
def _module_bytes(path: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError:
        return b""


def _hook_sources(spec: SourceSpec) -> list[str]:
    from .hooks import HOOK_REGISTRY

    named = spec.hooks.model_dump(exclude_none=True).values() if spec.hooks else ()
    code = (getattr(HOOK_REGISTRY.get(str(name)), "__code__", None) for name in named)
    return sorted({c.co_filename for c in code if c is not None})


def record_shape(spec: SourceSpec) -> str:
    """The digest of what shapes a record this source lands (rows, ``ingest``, normalization and hook bytes).
    It salts the cache key so a correction here is not hidden by already-cached AOIs until the TTL turns over."""
    stated = {
        "coverage": [row.model_dump(mode="json") for row in spec.coverage],
        "ingest": spec.ingest,
        "normalize": spec.normalize.model_dump(mode="json"),
        "vertical_datum": spec.vertical_datum,
    }
    digest = hashlib.sha256(json.dumps(
        stated, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8"))
    for path in _hook_sources(spec):
        digest.update(_module_bytes(path))
    return digest.hexdigest()[:16]


def _validate_row_datums(spec: SourceSpec, source_hint: str) -> None:
    """Every row states its zero as a frame, per record, or not at all; prose is a zero nothing can convert."""
    frames = served_frames()
    for row in spec.coverage:
        stated = (row.datum or "").strip()
        if not stated or stated == PER_RECORD or stated.lower() in frames:
            continue
        raise SpecLoadError(
            f"{source_hint}: {spec.name}'s {row.data_class} row states its "
            f"datum as {stated!r}, which names no frame the offset service "
            f"converts ({', '.join(sorted(frames))}). State the frame the "
            f"dataset's documentation counts from, {PER_RECORD!r} where each "
            "record carries its own zero, or nothing at all - prose names a "
            "surface nothing can bring another onto.")


#: Longest extent note: the match quotes it whole behind a prefix inside a 300-char wire field;
#: what the sentence leaves out belongs in the caveats.
_NOTE_LIMIT = 200


def _validate_row_notes(spec: SourceSpec, source_hint: str) -> None:
    for row in spec.coverage:
        note = row.extent.note or ""
        if len(note) <= _NOTE_LIMIT:
            continue
        raise SpecLoadError(
            f"{source_hint}: {spec.name}'s {row.data_class} row states an "
            f"extent note of {len(note)} characters, over the {_NOTE_LIMIT} a "
            "note may be. The match quotes it whole behind its own prefix in a "
            "wire field of 300, so a longer note leaves the excluded row "
            "unsendable. State the outline in one sentence and move the rest to "
            "the caveats.")


def load_spec(data: dict, *, source_hint: str = "<dict>") -> SourceSpec:
    """Validate a parsed row mapping into a :class:`SourceSpec`, raising :class:`SpecLoadError`."""
    if not isinstance(data, dict):
        raise SpecLoadError(f"{source_hint}: row must be a mapping, got {type(data).__name__}")
    try:
        spec = SourceSpec.model_validate(data)
    except ValidationError as exc:
        raise SpecLoadError(f"{source_hint}: invalid SourceSpec: {exc}") from exc
    _validate_row_datums(spec, source_hint)
    _validate_row_notes(spec, source_hint)
    return spec


def open_holes(node: Any, where: str = "") -> list[tuple[str, str]]:
    """``(path, need)`` of every ``{open_hole: need}`` in a parsed row: the place a drafted row states nothing yet."""
    if isinstance(node, dict):
        if set(node) == {"open_hole"}:
            return [(where or "<row>", str(node["open_hole"]))]
        return [h for key, value in node.items() for h in open_holes(value, f"{where}.{key}" if where else str(key))]
    if isinstance(node, list):
        return [h for i, value in enumerate(node) for h in open_holes(value, f"{where}[{i}]")]
    return []


def load_spec_from_path(path: Path) -> SourceSpec:
    """Load and validate one ``record.yaml``; an omitted or empty ``corpus`` is lifted from the sibling ``corpus.yaml``."""
    path = Path(path)
    try:
        with path.open() as fh:
            raw = yaml.safe_load(fh)
    except FileNotFoundError as exc:
        raise SpecLoadError(f"{path}: not found") from exc
    except yaml.YAMLError as exc:
        raise SpecLoadError(f"{path}: YAML parse error: {exc}") from exc

    if not isinstance(raw, dict):
        raise SpecLoadError(f"{path}: top-level YAML must be a mapping")

    holes = open_holes(raw)
    if holes:
        raise SpecLoadError(f"{path}: the row has {len(holes)} open hole(s), a field its draft could not state: "
                            + "; ".join(f"{where} ({need})" for where, need in holes))
    stac_id = raw.get("stac_id")
    if stac_id is not None and raw.get("id") != source_name(stac_id):
        raise SpecLoadError(f"{path}: id {raw.get('id')!r} is not the dotted name of stac_id {stac_id!r} "
                            f"({source_name(stac_id)!r})")
    access = dict(raw.get("access") or {})
    access["name"] = raw.get("id")
    access["stac_id"] = stac_id
    normalize = dict(access.get("normalize") or {})
    for field in ("units", "quantity"):
        if raw.get(field) is not None:
            normalize[field] = raw[field]
    access["normalize"] = normalize
    output = dict(access.get("output") or {})
    if output.get("layer_type") == "vector" and raw.get("geometry") is not None:
        style = dict(output.get("style") or {})
        style["geometry"] = raw["geometry"]
        output["style"] = style
    access["output"] = output
    coverage = []
    for entry in raw.get("types") or []:
        item = dict(entry)
        for field in ("resolution_m", "vertical_datum", "provenance", "window", "reach_km", "footprint"):
            if field not in item and field in raw:
                item[field] = raw[field]
        if "provenance" in item:
            item["kind"] = item.pop("provenance")
        if "vertical_datum" in item:
            item["datum"] = item.pop("vertical_datum")
        extent = dict(item.pop("extent", {}) or {})
        rings = item.pop("footprint", None)
        if rings is not None:
            extent["rings"] = rings
        item["extent"] = extent
        coverage.append(item)
    access["coverage"] = coverage
    access["items"] = raw.get("items")
    corpus = _read_sibling_corpus(path)
    access["docstring"] = corpus.get("docstring")
    access["caveats"] = corpus.get("caveats") or []
    access["corpus"] = corpus.get("spec_intents") or corpus.get("intents") or []
    return load_spec(access, source_hint=str(path))


def compose_specs_from_tree(root: Path | None = None) -> dict[str, SourceSpec]:
    """Walk ``**/record.yaml`` and return ``{name: SourceSpec}``; a malformed row is logged and skipped, a duplicate ``name`` is last-wins."""
    base = Path(root) if root is not None else _fetchers_root()
    composed: dict[str, SourceSpec] = {}
    for spath in sorted(base.rglob("record.yaml")):
        try:
            spec = load_spec_from_path(spath)
        except SpecLoadError:
            logger.warning("router.spec: skipping invalid record.yaml at %s", spath, exc_info=True)
            continue
        if spec.name in composed:
            logger.warning(
                "router.spec: duplicate row name %r (%s overrides earlier)",
                spec.name,
                spath,
            )
        composed[spec.name] = spec
    return composed
