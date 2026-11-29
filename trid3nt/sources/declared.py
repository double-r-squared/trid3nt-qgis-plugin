"""The source rows by name, read off the tree without parsing a row or importing a fetcher.

A row's directory carries its tool's name: ``<group>/<name>/source.yaml``."""

from __future__ import annotations

from pathlib import Path

__all__ = ["source_rows"]


def source_rows(root: Path | None = None) -> dict[str, Path]:
    """Every ``source.yaml`` under ``root`` (the sources tree by default) keyed by the directory name, in path order."""
    base = Path(root) if root is not None else Path(__file__).resolve().parent
    return {path.parent.name: path for path in sorted(base.rglob("source.yaml"))}
