"""The case folder a remote run binds: it reads what its bundle pins, checked, and what it wrote itself."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from trid3nt.errors import DeclarationError
from trid3nt.store import objects


def _digest_error() -> DeclarationError:
    return DeclarationError("A served input differs from its pin.", error_code="DIGEST_MISMATCH")


def bundled_path(root: Path, bucket: str, key: str) -> Path:
    """Where a bundle at ``root`` carries ``s3://bucket/key``: the folder's own bucket directory, but ``staged/cache``
    for the cache, which a link never serves."""
    return objects.FileStore(root / "staged" if bucket == "cache" else root).path(bucket, key)


class VerifiedStore(objects.FileStore):
    """The runner's case folder as a run's store: a pinned object reads from the bundle after its sha256 is checked,
    an object the run wrote itself from the folder, and any other read refuses."""

    def __init__(self, root: str | Path, pins: dict[str, str], bundle: str | Path, written: tuple[str, ...] = ()):
        super().__init__(root)
        self.pins = pins
        self.bundle = Path(bundle)
        self.written = set(written)

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        return VerifiedStore, (str(self.root), self.pins, str(self.bundle), tuple(sorted(self.written)))

    def _read(self, operation: str, bucket: str, key: str) -> Path:
        uri = f"s3://{bucket}/{key}"
        if uri in self.written:
            return super()._read(operation, bucket, key)
        try:
            expected = self.pins[uri]
        except KeyError:
            raise DeclarationError("The run requested an unpinned object.", error_code="REMOTE_INPUT_UNPINNED") from None
        source = bundled_path(self.bundle, bucket, key)
        if not source.is_file():
            raise self._missing(operation, bucket, key)
        if objects.sha256_of(source) != expected:
            raise _digest_error()
        return source

    def head_object(self, *, Bucket: str, Key: str, **_meta: Any) -> dict[str, Any]:
        target = self._read("HeadObject", Bucket, Key)
        return {"ContentLength": target.stat().st_size}

    def put_object(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        result = super().put_object(Bucket=Bucket, Key=Key, **kwargs)
        self.written.add(f"s3://{Bucket}/{Key}")
        return result


def bind_verified_store(pins: dict[str, str], root: Path, bundle: Path) -> None:
    """Bind this child process to the runner's case folder over its pins and block replay fetches."""
    from trid3nt.sources._router.router import bind_pin

    objects.bind_store(VerifiedStore(root, pins, bundle))

    def refuse(*args):
        raise DeclarationError("The run requested an unpinned object.", error_code="REMOTE_INPUT_UNPINNED")

    objects.served_client = refuse

    def reject(*args):
        raise DeclarationError("The run requested an unpinned source.", error_code="REMOTE_INPUT_UNPINNED")

    bind_pin(reject)
