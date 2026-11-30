"""One round trip through an engine's own image: a script in, a rundir out.

Every engine mounts its own ``scripts_dir()`` read-only at ``/drivers`` and a rundir at ``/data``, runs with no network,
and reads back whatever the script left; the script imports nothing from trid3nt. A sibling to ``run_solver``'s long-run dispatch.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Sequence

__all__ = ["scripts_dir", "run_image_script"]

logger = logging.getLogger("trid3nt.solver.image_script")


def scripts_dir(engine: str) -> Path:
    """The directory of ``engine``'s in-image scripts, mounted as ``/drivers``.

    They live beside the engine's Dockerfile under ``workers/``; this resolver is the only place the layout is named."""
    return Path(__file__).resolve().parents[2] / "workers" / engine / "scripts"


def run_image_script(*, image: str, engine: str, script: str, rundir: Path,
                     argv: Sequence[str], extra_mounts: Sequence[tuple[Path, str]] = (),
                     timeout_s: float, build: str = "") -> subprocess.CompletedProcess:
    """Run ``script`` inside ``image`` against ``rundir`` -> the finished process.

    ``extra_mounts`` are ``(host, container)`` pairs bound between the scripts and rundir mounts, in order; the container
    runs the digest the case pins for ``image``, ``build`` being the command a refusal names for a missing one."""
    from .images import pinned

    cmd = ["docker", "run", "--rm", "--network", "none",
          "-v", f"{scripts_dir(engine)}:/drivers:ro"]
    for host, target in extra_mounts:
        cmd += ["-v", f"{host}:{target}"]
    cmd += ["-v", f"{rundir}:/data"]
    cmd += [pinned(image, build), "python"]
    cmd += [f"/drivers/{script}", *argv]
    logger.info("%s: %s", script, " ".join(cmd))
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
