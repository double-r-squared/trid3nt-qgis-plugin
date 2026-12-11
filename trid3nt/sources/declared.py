"""The source rows by name, read off the tree without parsing a row or importing a fetcher.

A row's folder is its name: ``<publisher>/<dataset>[/<layer>]/record.yaml`` is the source ``publisher.dataset.layer``,
every segment a valid Python identifier. The publisher nodes and every prefix node are read off the rows, never listed."""

from __future__ import annotations

import re
from pathlib import Path

__all__ = ["source_name", "source_node", "source_rows"]

_DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def source_name(stac_id: str) -> str:
    """The dotted name of a publisher's STAC-convention id (``usgs/3dep/1-3-arcsec``): per path segment, lowercase,
    every run of non-alphanumerics one ``_``, and a leading digit spelled out (``3dep`` is ``three_dep``)."""
    segments = []
    for segment in stac_id.split("/"):
        word = re.sub(r"[^a-z0-9]+", "_", segment.lower()).strip("_")
        if not word:
            raise ValueError(f"STAC id {stac_id!r} has an empty segment")
        if word[0].isdigit():
            word = _DIGITS[int(word[0])] + ("" if word[1:2] in ("", "_") else "_") + word[1:]
        segments.append(word)
    return ".".join(segments)


def source_rows(root: Path | None = None) -> dict[str, Path]:
    """Every ``record.yaml`` under ``root`` (the sources tree by default) keyed by its dotted folder path, in path order."""
    base = Path(root) if root is not None else Path(__file__).resolve().parent
    return {".".join(path.parent.relative_to(base).parts): path for path in sorted(base.rglob("record.yaml"))}


def source_node(prefix: str, root: Path | None = None) -> dict[str, list[str]] | None:
    """What a prefix of the source names holds, or ``None`` when no row sits at or under it: its direct ``children``
    (a deeper prefix or a row) and every ``sources`` row beneath it. The empty prefix is the root: its children are
    the publishers."""
    names = list(source_rows(root))
    under = [name for name in names if not prefix or name.startswith(prefix + ".")]
    if not under:
        return None
    depth = len(prefix.split(".")) if prefix else 0
    children = sorted({".".join(name.split(".")[:depth + 1]) for name in under})
    return {"children": children, "sources": under}
