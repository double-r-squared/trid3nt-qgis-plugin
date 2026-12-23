"""WHICH CODE produced a run, and whether that code has moved since.

A run artifact outlives the tree that made it: the dispatch stamps the working
tree's identity, and a reader of that run gets a named warning back.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger("trid3nt.solver.code_provenance")

__all__ = ["ENGINE_PATHS", "code_identity", "engine_paths", "resolve_engine",
           "staleness"]

#: Repository root: this file is ``<root>/trid3nt/solver/``.
_REPO_ROOT = Path(__file__).resolve().parents[2]

#: What each engine's ANSWER depends on, repo-relative; widening to the whole tree would make every packet stale on every commit.
ENGINE_PATHS: dict[str, tuple[str, ...]] = {
    "telemac": ("workers/telemac/", "trid3nt/engines/telemac/",
                "trid3nt/templates/telemac/"),
    "modflow": ("workers/modflow/", "trid3nt/engines/modflow/",
                "trid3nt/templates/modflow/"),
    "geoclaw": ("workers/geoclaw/", "trid3nt/engines/geoclaw/",
                "trid3nt/templates/geoclaw/"),
    "pestpp": ("workers/pestpp/", "trid3nt/engines/pestpp/",
                "trid3nt/templates/pestpp/"),
    "epanet": ("workers/epanet/", "trid3nt/engines/epanet/",
                "trid3nt/templates/epanet/"),
    "openquake": ("workers/openquake/", "trid3nt/engines/openquake/",
                  "trid3nt/templates/openquake/"),
    "swmm": ("workers/swmm/", "trid3nt/engines/swmm/", "trid3nt/templates/swmm/"),
    "pelicun": ("workers/pelicun/", "trid3nt/engines/pelicun/"),
    "mascaret": ("workers/telemac/", "trid3nt/engines/mascaret/", "trid3nt/templates/mascaret/"),
}

#: A commit list is a warning, not a changelog: past this many, the warning says how many and shows the newest.
_MAX_LISTED_COMMITS = 12


def _git(*args: str, empty_ok: bool = False) -> str | None:
    """Run git in the repo root; ``None`` on failure. ``empty_ok`` separates "succeeded and said nothing" (the clean case) from "failed"."""
    try:
        out = subprocess.run(  # noqa: S603 -- argv list, no shell
            ["git", "-C", str(_REPO_ROOT), *args],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or ("" if empty_ok else None)


def resolve_engine(engine: str) -> str | None:
    """An engine name - a run record's ``engine`` field - or ``None`` when undeclared.
    One solver registration per engine, so the name a run was dispatched under IS
    the engine and there is nothing to map."""
    key = str(engine or "").strip().lower()
    return key if key in ENGINE_PATHS else None


def engine_paths(engine: str) -> tuple[str, ...]:
    """The repo paths whose commits can change ``engine``'s answers."""
    resolved = resolve_engine(engine)
    return ENGINE_PATHS[resolved] if resolved else ()


def code_identity() -> dict[str, Any]:
    """The working tree's identity, for stamping onto a dispatch.
    ``dirty`` is the honest half, an uncommitted edit falsifying a bare sha. Never
    raises: a non-git checkout stamps ``None``, which reads as unknown."""
    sha = _git("rev-parse", "HEAD")
    if sha is None:
        return {"code_sha": None, "code_dirty": None}
    status = _git("status", "--porcelain")
    return {"code_sha": sha, "code_dirty": bool(status)}


def staleness(*, code_sha: str | None, engine: str | None,
              code_dirty: bool | None = None) -> dict[str, Any] | None:
    """What has changed in ``engine``'s paths since ``code_sha``, as a warning.
    ``None`` means only that the run came from this exact commit with a clean tree;
    an unanswerable question returns a warning that says it is unknown."""
    engine_key = resolve_engine(engine) or str(engine or "").strip().lower()
    paths = engine_paths(engine_key)
    if not code_sha:
        return {"kind": "code_identity_unknown",
                "message": ("this run recorded no code identity, so whether the "
                            "engine has changed since it ran cannot be answered")}
    if not paths:
        return {"kind": "engine_paths_unknown", "code_sha": code_sha,
                "message": (f"no code paths are declared for engine {engine!r}, so "
                            "whether it has changed since this run cannot be "
                            "answered")}
    log = _git("log", "--oneline", f"{code_sha}..HEAD", "--", *paths,
               empty_ok=True)
    if log is None:
        head = _git("rev-parse", "HEAD")
        if head == code_sha:
            return None if not code_dirty else _dirty_only(code_sha)
        return {"kind": "code_history_unreadable", "code_sha": code_sha,
                "message": (f"the commits between {code_sha[:9]} and this tree "
                            "could not be read, so engine drift is unknown")}
    commits = [line for line in log.splitlines() if line.strip()]
    if not commits:
        return None if not code_dirty else _dirty_only(code_sha)
    shown = commits[:_MAX_LISTED_COMMITS]
    more = len(commits) - len(shown)
    return {
        "kind": "engine_code_moved",
        "code_sha": code_sha,
        "engine": engine_key,
        "paths": list(paths),
        "commit_count": len(commits),
        "commits": shown,
        "message": (
            f"STALE vs CODE: {len(commits)} commit(s) have touched the "
            f"{engine_key} engine's paths since this run was dispatched at "
            f"{code_sha[:9]}"
            + (f" (newest {len(shown)} listed, {more} more)" if more else "")
            + "; the numbers below came from the older code."
        ),
    }


def _dirty_only(code_sha: str) -> dict[str, Any]:
    """The tree is at the run's commit but carries uncommitted edits."""
    return {
        "kind": "working_tree_dirty",
        "code_sha": code_sha,
        "message": ("the tree is at this run's commit but carries uncommitted "
                    "changes, so what produced these numbers is not fully "
                    "recorded anywhere"),
    }
