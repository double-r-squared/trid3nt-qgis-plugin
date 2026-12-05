"""Verified value bundles and atomic publication of a case's link graph."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from trid3nt.errors import DeclarationError
from trid3nt.inputs.link_values import read_value, slot_value, write_value
from trid3nt.store import objects

from .lock import Lock, _check, _freeze, _suffix, _thaw, canonical

SCHEMA_VERSION = 1
logger = logging.getLogger(__name__)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def graphs(data: Mapping[str, Any]) -> Mapping[str, Any]:
    table = data.get("chains")
    if table is None:
        return {}
    if table.get("version") != SCHEMA_VERSION:
        raise DeclarationError("This case uses an unsupported link lock version.", error_code="CHAIN_LOCK_VERSION")
    return table["models"]


def kept_files(data: Mapping[str, Any]) -> dict[str, str]:
    return {path: checksum for graph in graphs(data).values() for row in graph["links"].values()
            for path, checksum in row["files"].items()}


def _refusal(code: str, address: str) -> DeclarationError:
    return DeclarationError(f"{address}: {code}.", error_code=code)


def checkpoint_path(root: Path, name: str) -> Path:
    path = root / name
    if path.is_symlink() or not path.resolve().is_relative_to(root) or Path(name).is_absolute():
        raise _refusal("CHAIN_PATH_ESCAPE", "checkpoint")
    return path


def _copy_new(source: Path, target: Path) -> bool:
    if target.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent) as part:
        shutil.copyfile(source, part.name)
        try:
            os.link(part.name, target)
        except FileExistsError:
            return False
    return True


def sweep(lock: Lock, previous: Mapping[str, Any]) -> None:
    """Remove dropped managed files once all current and archived pins are considered."""
    from .case import _pinned_rows, _template_hashes
    from .runner import Lease

    candidates = {path for row in previous.get("links", {}).values()
                  for path, location in row["locations"].items() if path == location}
    candidates.difference_update(kept_files(lock.data))
    if not candidates:
        return
    if any(Lease(lock.root, path.parent.name).live() for path in (lock.root / "runs").glob("*/runner.json")):
        return
    snapshots = [lock.data]
    try:
        for name, checksum in lock.data.get("versions", {}).items():
            path = lock.local(name)
            _check(path, checksum)
            snapshots.append(json.loads(path.read_bytes()))
    except (OSError, ValueError, objects.DigestMismatchError):
        return
    for snapshot in snapshots:
        candidates.difference_update(kept_files(snapshot))
        candidates.difference_update(f"data/{checksum}.py" for checksum in _template_hashes(snapshot))
        for entry in _pinned_rows(snapshot):
            candidates.discard(lock.relative(entry["uri"]))
            candidates.difference_update(entry.get("files", {}))
        for model in snapshot.get("models", {}).values():
            candidates.difference_update((model.get("finished") or {}).get("files", {}))
        for files in snapshot.get("studies", {}).values():
            candidates.difference_update(files)
        candidates.difference_update(snapshot.get("remote_files", {}))
    for name in candidates:
        path = lock.root / name
        if path.parent == lock.root / "data" and not path.is_symlink():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("CHAIN_SWEEP_FAILED")


class Values:
    """Materialize content-addressed bundles and hold explicit outputs until commit."""

    def __init__(self, lock: Lock, scratch: Path, *, served: bool = False) -> None:
        self.lock = lock
        self.scratch = scratch
        self.served = served
        self.root = lock.root
        self.paths: dict[str, Path] = {}
        self.explicit: dict[str, tuple[str, str]] = {}

    def _artifact(self, path: Path) -> str:
        sha = objects.sha256_of(path)
        relative = f"data/{sha}{_suffix(path.name)}"
        cached = self.scratch / Path(relative).name
        if not cached.exists():
            shutil.copyfile(path, cached)
        self.paths[relative] = cached
        return relative

    def encode(self, value: Any, *, derived: bool = False) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(dir=self.scratch) as scratch:
            staging = Path(scratch)
            kind, payload = write_value(value, lambda ext: staging / f"value{ext}")
            refs: dict[str, str] = {}

            def object_ref(uri: str) -> str:
                from trid3nt.routines._hydrology_common import _stage_uri_local

                path = Path(_stage_uri_local(uri, scratch, f"object-{len(refs)}"))
                relative = self._artifact(path)
                refs[relative] = Path(relative).stem
                return f"s3://{relative}"

            primary = None
            if kind == "series_map":
                items = {}
                for name, item in payload["items"].items():
                    relative = self._artifact(Path(item["path"]))
                    refs[relative] = Path(relative).stem
                    items[name] = {**item, "path": relative}
                payload = {"items": items}
            elif kind in {"frame", "array", "pandas_series", "pandas_frame"}:
                primary = self._artifact(Path(payload["path"]))
                refs[primary] = Path(primary).stem
                payload = {**payload, "path": primary}
            elif kind in {"raster", "vector"}:
                from trid3nt.inputs.geometry import source_uri

                uri = source_uri(value)
                if isinstance(uri, (str, os.PathLike)):
                    preserved = object_ref(os.fspath(uri))
                    primary = preserved[5:]
                    if isinstance(payload, Mapping):
                        payload = {**payload, "uri": preserved}
                    elif hasattr(payload, "model_copy"):
                        updates = {"uri": preserved}
                        if derived:
                            updates["layer_id"] = f"chain-{Path(primary).stem[:16]}"
                        payload = payload.model_copy(update=updates)
                    else:
                        payload = preserved
            elif derived and isinstance(payload, (list, tuple)):
                from trid3nt_contracts.execution import LayerURI

                kept = []
                for item in payload:
                    if isinstance(item, LayerURI):
                        pinned = object_ref(item.uri)
                        item = item.model_copy(update={"uri": pinned, "layer_id": f"chain-{Path(pinned).stem[:16]}"})
                    kept.append(item)
                payload = tuple(kept) if isinstance(payload, tuple) else kept

            def reference(uri: str) -> str:
                return uri if uri[5:] in refs else object_ref(uri)

            frozen = _freeze(payload, reference, all_s3=True)
            envelope_body = canonical(frozen)
            envelope = f"data/{hashlib.sha256(envelope_body).hexdigest()}.json"
            envelope_path = self.scratch / Path(envelope).name
            if not envelope_path.is_file():
                envelope_path.write_bytes(envelope_body)
            self.paths[envelope] = envelope_path
        return {"format": kind, "envelope": envelope, "objects": refs,
                "primary": primary or envelope, "output": Path(envelope).stem}

    def restored(self, row: Mapping[str, Any], address: str) -> bool:
        kept = row["files"]
        if not kept:
            return False
        for key, checksum in kept.items():
            path = self.local(key)
            if not path.is_file() and self.lock.data.get("served"):
                self.lock._served(key, checksum, checkpoint=True)
            if not path.is_file():
                raise _refusal("CHAIN_KEPT_MISSING", address)
            try:
                _check(path, checksum)
            except objects.DigestMismatchError as exc:
                raise _refusal("DIGEST_MISMATCH", address) from exc
        for key, destination in row["locations"].items():
            path = self.local(destination)
            if Path(key).suffix != path.suffix:
                canonical_path = self.scratch / Path(key).name
                _copy_new(path, canonical_path)
                path = canonical_path
            self.paths[key] = path
        return True

    def local(self, name: str) -> Path:
        return checkpoint_path(self.root, name)

    def materialize(self, row: dict[str, Any], *, keep: bool, to: str | Path | None, address: str) -> None:
        refs = {row["envelope"]: row["output"], **row["objects"]}
        row["locations"], row["files"] = {}, {}
        destination = None
        if to is not None:
            destination = self.destination(to, address)
            if destination in self.explicit and self.explicit[destination][1] != address:
                raise _refusal("CHAIN_PATH_COLLISION", address)
            self.explicit[destination] = row["primary"], address
        if keep or destination is not None:
            row["locations"] = {key: destination if key == row["primary"] and destination is not None else key
                                for key in refs}
            row["files"] = {row["locations"][key]: checksum for key, checksum in refs.items()}

    def destination(self, to: str | Path, address: str) -> str:
        raw = Path(to)
        path = raw if raw.is_absolute() else self.root / raw
        resolved = path.resolve()
        if path != resolved or not resolved.is_relative_to(self.root) or resolved == self.root:
            raise _refusal("CHAIN_PATH_ESCAPE", address)
        relative = resolved.relative_to(self.root)
        if (relative.parts[0] in {"cache", "runs", "versions", "templates", "studies"}
                or any(part.startswith(".") for part in relative.parts)
                or relative.name in {"case.py", "trid3nt.lock"}
                or relative.parent == Path("data") and len(relative.stem) == 64):
            raise _refusal("CHAIN_PATH_COLLISION", address)
        return relative.as_posix()

    def decode(self, row: Mapping[str, Any], *, slot: bool = False) -> Any:
        def path(key: str) -> Path:
            if slot and key in row["objects"] and row["format"] not in {"frame", "pandas_series", "pandas_frame"}:
                target = self.root / "cache" / "chain-inputs" / Path(key).name
                _copy_new(self.paths[key], target)
                _check(target, row["objects"][key])
                return target
            return self.paths[key]

        def replace_refs(value: Any) -> Any:
            if isinstance(value, str) and value.startswith("s3://") and value[5:] in row["objects"]:
                pinned = path(value[5:])
                if slot and self.served:
                    bucket = objects.cache_bucket()
                    if not bucket:
                        raise _refusal("CHAIN_CACHE_BUCKET_REQUIRED", "chain")
                    key = f"chain-inputs/{pinned.name}"
                    objects.client().upload_file(str(pinned), bucket, key)
                    return f"s3://{bucket}/{key}"
                if not self.served and pinned.is_relative_to(self.root):
                    relative = pinned.relative_to(self.root)
                    if relative.parts[0] in objects.CASE_BUCKETS:
                        return f"s3://{relative.as_posix()}"
                return str(pinned)
            if isinstance(value, dict):
                return {key: replace_refs(item) for key, item in value.items()}
            if isinstance(value, list):
                return [replace_refs(item) for item in value]
            return value

        document = json.loads(path(row["envelope"]).read_bytes())
        held = _thaw(replace_refs(document))
        value = read_value(row["format"], held, path)
        return slot_value(row["format"], value, held, path) if slot else value

    @contextmanager
    def publish(self, links: Mapping[str, Any], previous: Mapping[str, Any]) -> Iterator[None]:
        old_paths = {path: address for address, row in previous.get("links", {}).items()
                     for path in row["files"] if path not in row["objects"] and path != row["envelope"]}
        created: list[Path] = []
        try:
            for address, row in links.items():
                for key, name in row["locations"].items():
                    target, source = self.local(name), self.paths[key]
                    try:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if name == key:
                            os.link(source, target)
                        elif not _copy_new(source, target):
                            raise FileExistsError
                    except FileExistsError:
                        expected = row["files"][name]
                        if name != key and old_paths.get(name) != address:
                            raise _refusal("CHAIN_PATH_COLLISION", address) from None
                        try:
                            _check(target, expected)
                        except (OSError, objects.DigestMismatchError) as exc:
                            raise _refusal("CHAIN_PATH_COLLISION" if name != key else "DIGEST_MISMATCH",
                                           address) from exc
                    else:
                        created.append(target)
            yield
        except BaseException:
            for path in reversed(created):
                path.unlink()
            raise
