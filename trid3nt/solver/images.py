"""The image an engine runs in, by digest: a tag is resolved once into the case's lock and every launch reads it from there.

A bound lock holds ``images`` (tag -> ``repo@sha256:...``); a replay launches the pinned digest and a digest docker
lacks refuses by name, never pulling and never falling back to the tag. With no lock bound the tag resolves on each call.
"""

from __future__ import annotations

import contextvars
import subprocess
from typing import Any

__all__ = ["bind_lock", "pinned", "reset_lock", "resolve"]

#: The bound case lock: its ``data["images"]`` is the pin table; ``None`` outside a case.
_LOCK: contextvars.ContextVar[Any] = contextvars.ContextVar("trid3nt_image_lock", default=None)

_INSPECT_TIMEOUT_S = 25.0


def bind_lock(lock: Any) -> contextvars.Token:
    """Pin every image this task resolves into ``lock`` -> the token that unbinds it."""
    return _LOCK.set(lock)


def reset_lock(token: contextvars.Token) -> None:
    _LOCK.reset(token)


def _held(reference: str) -> bool:
    try:
        asked = subprocess.run(  # noqa: S603 -- argv list, no shell
            ["docker", "image", "inspect", "--format", "{{.Id}}", reference],
            capture_output=True, text=True, timeout=_INSPECT_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return True
    return asked.returncode == 0 or "no such image" not in asked.stderr.lower()


def resolve(image: str, build: str) -> str:
    """The ``repo@sha256:...`` reference docker holds ``image`` under; a tag docker lacks, or holds without a digest, refuses
    ``ENGINE_IMAGE_MISSING`` naming the image and its build."""
    from .solver import EngineImageMissing

    if "@sha256:" in image:
        return image
    try:
        asked = subprocess.run(  # noqa: S603 -- argv list, no shell
            ["docker", "image", "inspect", "--format", "{{range .RepoDigests}}{{println .}}{{end}}", image],
            capture_output=True, text=True, timeout=_INSPECT_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return image
    if asked.returncode != 0:
        if "no such image" in asked.stderr.lower():
            raise EngineImageMissing(
                f"the engine image {image} is not on this machine's docker, so the run cannot start: "
                f"build it with {build}")
        return image
    repository = image.rsplit(":", 1)[0] if ":" in image.rsplit("/", 1)[-1] else image
    digests = [line.strip() for line in asked.stdout.splitlines() if line.strip()]
    chosen = next((line for line in digests if line.startswith(f"{repository}@")), digests[0] if digests else "")
    if not chosen:
        raise EngineImageMissing(
            f"docker holds the engine image {image} under no digest, so the run cannot be pinned to it: "
            f"rebuild it with {build}")
    return chosen


def pinned(image: str, build: str) -> str:
    """The reference ``image`` launches as: the bound lock's pin where it holds one - refused by name when docker no longer
    has that digest - otherwise the digest it resolves to now, pinned in the lock where one is bound."""
    from .solver import EngineImageMissing

    lock = _LOCK.get()
    if lock is None:
        return resolve(image, build)
    table = lock.data.get("images") or {}
    held = table.get(image)
    if held is not None:
        if not _held(held):
            raise EngineImageMissing(
                f"the case pins the engine image {image} as {held}, which this machine's docker does not hold, so the run "
                f"cannot replay: restore that image; the pin is never replaced by the tag")
        return held
    reference = resolve(image, build)
    if "@sha256:" in reference and reference != image:
        lock.data.setdefault("images", {})[image] = reference
    return reference
