"""The cases a person has: the case folders under the one case root, each named by its title, its id in ``case.json``.

Folders are the only list of cases; the daemon, the plugin and a notebook list, open, rename, delete and export
through these functions. ``case.json`` travels with the folder, so a case moves between the plugin and a notebook
unchanged. Chat logs and session state stay with the daemon, linked by the id recorded here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from trid3nt_contracts import new_ulid, now_utc
from trid3nt_contracts.case import CaseSummary

from trid3nt.errors import DeclarationError

__all__ = ["CASE_FILE", "case_layers", "case_overview", "cases_root", "create_case", "delete_case", "ensure_identity", "export_case",
           "find_case", "get_case", "list_cases", "rename_case", "set_case_bbox"]

CASE_FILE = "case.json"

#: What a case never exports or serves: its cache, which any run rebuilds, and the dotted working files beside it.
_EXPENDABLE = "cache"
_UNTITLED = "Untitled Case"
_FOUND: dict[str, Path] = {}


def cases_root() -> Path:
    """The one directory case folders live in: the ``CASES_ROOT`` setting, else ``$TRID3NT_HOME/cases``."""
    from trid3nt.settings import startup

    stated = str(startup("CASES_ROOT")).strip()
    if stated:
        return Path(stated).expanduser()
    home = os.environ.get("TRID3NT_HOME")
    return (Path(home) if home else Path.home() / ".trid3nt").expanduser() / "cases"


def folder_name(title: str) -> str:
    """The folder a title names: path separators and control characters read as hyphens, never a leading dot."""
    name = re.sub(r"[^\w .,()+-]+", "-", str(title).strip(), flags=re.UNICODE)
    name = re.sub(r"\s+", " ", name).strip(" .-")[:80].strip(" .-")
    return name or "case"


def _read(root: Path) -> CaseSummary | None:
    try:
        return CaseSummary.model_validate(json.loads((root / CASE_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def _write(root: Path, summary: CaseSummary) -> CaseSummary:
    body = summary.model_dump(mode="json", include={"case_id", "title", "created_at", "updated_at", "bbox"})
    part = root / f".{CASE_FILE}.part"
    part.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    part.replace(root / CASE_FILE)
    return summary


def ensure_identity(root: Path, *, title: str | None = None) -> CaseSummary:
    """The case a directory is: its recorded identity, or a new id and the title (else the folder's name) recorded."""
    held = _read(root)
    if held is not None:
        _FOUND[held.case_id] = root
        return held
    now = now_utc()
    root.mkdir(parents=True, exist_ok=True)
    made = _write(root, CaseSummary(case_id=new_ulid(), title=title or root.name, created_at=now, updated_at=now))
    _FOUND[made.case_id] = root
    return made


def create_case(title: str = _UNTITLED, *, bbox: Any = None) -> CaseSummary:
    """A new case folder under the case root, named by ``title`` (a number follows a name already taken), holding the
    case layout and its identity; ``bbox`` is the area the case is about."""
    from .case import _LAYOUT

    title = str(title).strip() or _UNTITLED
    parent = cases_root()
    parent.mkdir(parents=True, exist_ok=True)
    root = _claim(parent, folder_name(title))
    for name in _LAYOUT:
        (root / name).mkdir()
    now = now_utc()
    made = _write(root, CaseSummary(case_id=new_ulid(), title=title, created_at=now, updated_at=now,
                                    bbox=tuple(bbox) if bbox is not None else None))
    _FOUND[made.case_id] = root
    return made


def _claim(parent: Path, base: str) -> Path:
    """Make and return the first free folder named ``base``, else ``base 2``, ``base 3``..."""
    number = 1
    while True:
        root = parent / (base if number == 1 else f"{base} {number}")
        try:
            root.mkdir()
            return root
        except FileExistsError:
            number += 1


def _folders() -> list[Path]:
    parent = cases_root()
    return sorted(path for path in parent.iterdir() if path.is_dir() and not path.name.startswith(".")
                  and (path / CASE_FILE).is_file()) if parent.is_dir() else []


def list_cases() -> list[CaseSummary]:
    """Every case folder under the case root as its summary, newest first."""
    rows = []
    for path in _folders():
        if (held := _read(path)) is not None:
            _FOUND[held.case_id] = path
            rows.append(held)
    return sorted(rows, key=lambda row: row.updated_at, reverse=True)


def find_case(case_id: str | os.PathLike[str]) -> Path | None:
    """The folder of the case this id, folder name under the case root, or path names, or ``None``; never creates one."""
    if isinstance(case_id, str):
        known = _FOUND.get(case_id)
        if known is not None and (held := _read(known)) is not None and held.case_id == case_id:
            return known
        _FOUND.pop(case_id, None)
        list_cases()
        if case_id in _FOUND:
            return _FOUND[case_id]
    text = os.fspath(case_id).strip()
    if not text:
        return None
    bare = isinstance(case_id, str) and "/" not in text and os.sep not in text and text not in {".", ".."} \
        and not text.startswith("~")
    folder = cases_root() / text if bare else Path(text).expanduser()
    return folder.resolve() if (folder / CASE_FILE).is_file() else None


def get_case(case_id: str) -> CaseSummary | None:
    """The summary of the case with this id, or ``None``."""
    root = find_case(case_id)
    return _read(root) if root is not None else None


def _require(case_id: str) -> Path:
    root = find_case(case_id)
    if root is None:
        raise DeclarationError(f"no case folder holds the id {case_id}.", error_code="CASE_NOT_FOUND")
    return root


def rename_case(case_id: str, title: str) -> CaseSummary:
    """Retitle a case and move its folder to the name the title gives; refused while one of its runs is under way."""
    from .runner import Lease

    root, title = _require(case_id), str(title).strip()
    if not title:
        raise DeclarationError("a case title is a non-empty string.", error_code="CASE_TITLE_INVALID")
    held = _read(root)
    wanted = folder_name(title)
    if wanted != root.name:
        if any(Lease(root, path.name).live() for path in (root / "runs").glob("*") if path.is_dir()):
            raise DeclarationError("a run is under way in this case; rename it when the run ends.",
                                   error_code="CASE_RUN_LIVE")
        target = _claim(root.parent, wanted)
        target.rmdir()
        root = root.rename(target)
    _FOUND[case_id] = root
    return _write(root, held.model_copy(update={"title": title, "updated_at": now_utc()}))


def set_case_bbox(case_id: str, bbox: Any) -> CaseSummary:
    """Pin the area a case is about (west, south, east, north), or clear it with ``None``."""
    root = _require(case_id)
    return _write(root, _read(root).model_copy(update={"bbox": tuple(bbox) if bbox is not None else None,
                                                       "updated_at": now_utc()}))


def delete_case(case_id: str) -> None:
    """Remove the case folder with everything in it."""
    root = _require(case_id)
    _FOUND.pop(case_id, None)
    shutil.rmtree(root)


def case_overview(case_id: str) -> dict[str, Any]:
    """What a case folder holds, for a client opening it: its models by name with the template and version each ran
    (the lock's rows, then the lock snapshot of each version that ran), the runs its journals record - the case's
    own and each run folder's - and the case script's text."""
    from trid3nt.store.journal import read_records

    from .lock import Lock

    root = _require(case_id)
    rows: dict[str, Any] = {}
    for snapshot in sorted((root / "versions").glob("*.lock")):
        try:
            rows.update(json.loads(snapshot.read_text(encoding="utf-8")).get("models", {}))
        except (OSError, ValueError):
            continue
    rows.update(Lock(root).data.get("models", {}))
    models = {name: {"template": (row.get("template") or {}).get("name"), "version": row.get("model")}
              for name, row in rows.items()}
    journals = [root / "runs" / "run_journal.jsonl", *sorted(root.glob("runs/*/runs/run_journal.jsonl"))]
    runs = [{"run_id": row.get("run_id"), "model": row.get("model") or row.get("template"),
             "version": row.get("version"), "recorded_at": row.get("recorded_at"),
             "outputs": len(row.get("outputs") or ())}
            for journal in journals for row in read_records(journal)]
    script = root / "case.py"
    return {"models": models, "runs": runs,
            "script": script.read_text(encoding="utf-8") if script.is_file() else ""}


def case_layers(case_id: str) -> list[dict[str, Any]]:
    """The layers the case's runs published, off the outputs of their journal records (the case's own and each run
    folder's), as the rows a client maps; the last record of a layer stands."""
    from trid3nt_contracts.execution import LayerURI

    from trid3nt.render.layer_uri_emit import summary_of
    from trid3nt.store.journal import read_records

    root = _require(case_id)
    found: dict[str, dict[str, Any]] = {}
    for journal in [root / "runs" / "run_journal.jsonl", *sorted(root.glob("runs/*/runs/run_journal.jsonl"))]:
        for record in read_records(journal):
            for row in record.get("outputs") or ():
                try:
                    layer = LayerURI.model_validate(row)
                except ValueError:
                    continue
                found[layer.layer_id] = summary_of(layer).model_dump(mode="json")
    return list(found.values())


def export_case(case_id: str | os.PathLike[str], destination: str | os.PathLike[str] | None = None, *,
                data: bool = True) -> Path:
    """Package a case folder as one zip -> its path: every kept file at its path under the folder's name, never the
    cache. A case linked to a store is packed first, so the zip holds every pinned object; unzipped anywhere,
    ``case(path)`` opens it and replays it byte for byte. ``data=False`` is the light form: no runs and no pinned
    file but the held template sources, so the case replays by refetching and refuses ``DIGEST_MISMATCH`` where a
    source now answers other bytes."""
    from .case import Case

    root = find_case(case_id)
    if root is None:
        raise DeclarationError(f"{case_id} is not a case folder.", error_code="CASE_NOT_FOUND")
    held = Case(root)
    if held.lock.data.get("served"):
        with held.bound():
            held.pack()
    left_out: set[str] = set()
    if not data:
        from .case import _template_hashes, pinned_files

        templates = {f"data/{sha256}.py" for sha256 in _template_hashes(held.lock.data)}
        left_out = set(pinned_files(held.lock)) - templates
    target = Path(destination) if destination is not None else Path.cwd() / f"{root.name}.zip"
    part = target.with_name(f".{target.name}.part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if (path.is_file() and relative.parts[0] != _EXPENDABLE
                    and (data or relative.parts[0] != "runs" and relative.as_posix() not in left_out)
                    and not any(part.startswith(".") for part in relative.parts)):
                archive.write(path, (Path(root.name) / relative).as_posix())
    part.replace(target)
    return target
