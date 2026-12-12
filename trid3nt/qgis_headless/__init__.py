"""The headless QGIS process: the Processing registry the inventory reads, and the execution of one algorithm.

PyQGIS runs in its own process on the system interpreter (``runner.py``); the agent environment cannot import it, and
QGIS's GDAL stays out of the process rasterio and pyogrio load theirs into. The registry is read once into
``registry.json`` beside this file (every provider the machine had when it was read); ``refresh_registry`` reads the
machine's own into ``$TRID3NT_HOME/qgis/registry.json``, which then replaces it. A machine with no PyQGIS lists every
algorithm as unavailable and runs none.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

__all__ = ["QgisUnavailableError", "available", "provider_version", "refresh_registry", "registry", "run"]

#: The interpreter that carries PyQGIS (the distribution's), unless the environment names another.
_PYTHON = os.environ.get("TRID3NT_QGIS_PYTHON", "/usr/bin/python3")
_RUNNER = Path(__file__).with_name("runner.py")
_SNAPSHOT = Path(__file__).with_name("registry.json")


class QgisUnavailableError(RuntimeError):
    """PyQGIS cannot run on this machine, or the algorithm failed in it; the message is QGIS's own."""

    error_code = "QGIS_UNAVAILABLE"
    retryable = False

    def __init__(self, message: str, error_code: str = "QGIS_UNAVAILABLE") -> None:
        super().__init__(message)
        self.error_code = error_code


def _home() -> Path:
    home = os.environ.get("TRID3NT_HOME")
    return (Path(home) if home else Path.home() / ".trid3nt").expanduser() / "qgis"


@lru_cache(maxsize=1)
def available() -> bool:
    """Whether the system interpreter imports PyQGIS."""
    try:
        done = subprocess.run([_PYTHON, "-c", "import qgis.core"], capture_output=True, timeout=60,
                              env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def registry() -> dict[str, Any]:
    """``{"qgis": version, "algorithms": [...]}``: this machine's registry when it was read, else the shipped one."""
    own = _home() / "registry.json"
    return _read(own if own.is_file() else _SNAPSHOT)


@lru_cache(maxsize=4)
def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def refresh_registry(path: Path | None = None) -> Path:
    """Read the Processing registry of every provider this machine has into ``path`` (its own cache by default)."""
    target = path or _home() / "registry.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    _call("inventory", target)
    _read.cache_clear()
    return target


def _call(command: str, *files: Path) -> dict[str, Any]:
    """One runner invocation; its last file is where it writes, and an ``error`` there is raised verbatim."""
    if not available():
        raise QgisUnavailableError("PyQGIS is not available on this machine; no QGIS algorithm can run here.")
    done = subprocess.run([_PYTHON, str(_RUNNER), command, *map(str, files)], capture_output=True, text=True,
                          env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    out = json.loads(files[-1].read_text(encoding="utf-8")) if files[-1].is_file() else {}
    if done.returncode != 0 or "error" in out:
        raise QgisUnavailableError(out.get("error") or done.stderr[-4000:] or "the QGIS process failed",
                                   "QGIS_ALGORITHM_FAILED")
    return out


def provider_version(row: dict[str, Any]) -> str:
    """The pin of one registry row, in the form ``run`` reports."""
    return f"{row['provider']}:{registry()['qgis']}:{row['provider_version']}"


def run(algorithm: str, params: dict[str, Any], directory: Path) -> dict[str, Any]:
    """Run one Processing algorithm in the headless process. A layer parameter is a file path; every output is written
    under ``directory``, which the caller owns. Returns ``{"layers": [...], "values": {...}, "provider_version": ...}``,
    each layer with its ``output`` name, kind, crs, extent and ``source`` file."""
    with tempfile.TemporaryDirectory(prefix="qgis-run-") as scratch:
        request, result = Path(scratch, "request.json"), Path(scratch, "result.json")
        request.write_text(json.dumps({"algorithm": algorithm, "params": params, "directory": str(directory)}),
                           encoding="utf-8")
        return _call("run", request, result)
