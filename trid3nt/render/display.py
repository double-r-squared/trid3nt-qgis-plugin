"""The one display interface: ``show``, ``chart``, ``fetched`` and ``register_backend``.

A backend is any object with some of ``show``, ``chart``, ``fetched`` and ``image``; the matplotlib backend
(``trid3nt.workspace.view``) is registered by default and a host registers its own, the plugin's map, at start-up.
A display given a ``run_id`` belongs to that run: its PNG is written under the run, replaced on a repeat of the
name, and no figure is returned. A display with no run writes no image - the case holds a run's views only.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Mapping

__all__ = ["backends", "chart", "fetched", "register_backend", "show", "write_view"]

logger = logging.getLogger("trid3nt.render.display")

_BACKENDS: dict[str, Any] = {}

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def register_backend(name: str, backend: Any) -> None:
    """Register ``backend`` under ``name``; a second registration under the same name replaces the first."""
    _BACKENDS[name] = backend


def backends() -> Mapping[str, Any]:
    """The registered backends; matplotlib joins on first read unless a host registered its own under that name."""
    if "matplotlib" not in _BACKENDS:
        from trid3nt.workspace.view import backend

        _BACKENDS["matplotlib"] = backend
    return dict(_BACKENDS)


def show(source: Any, *, root: str | Path | None = None, mesh: bool = False, frame: int = -1,
         run_id: str | None = None, name: str | None = None) -> list[Any]:
    """Display a layer row, a chart payload or a Result -> the figures the backends drew.

    With ``run_id`` the display is the run's own: its image is written under the run and no figure is drawn."""
    if run_id is not None:
        write_view(run_id, source, name=name, root=root)
        return []
    figures: list[Any] = []
    for backend in backends().values():
        if hasattr(backend, "show"):
            figures.extend(backend.show(source, root=root, mesh=mesh, frame=frame) or ())
    return figures


def chart(payload: Mapping[str, Any], *, run_id: str | None = None, name: str | None = None) -> list[Any]:
    """Display a chart payload -> the figures the backends drew, or, with ``run_id``, write its image under the run."""
    if run_id is not None:
        write_view(run_id, payload, name=name)
        return []
    figures: list[Any] = []
    for backend in backends().values():
        if hasattr(backend, "chart"):
            figures.extend(backend.chart(payload) or ())
    return figures


def fetched(spec: Any, params: dict[str, Any], layer: Any, *, visualize: Any, purpose: str | None) -> None:
    """The fetch door's hand-off: give fetched data to every backend that takes it when DISPLAY_FETCHED is on.

    With no such backend nothing is read and nothing shown; a failure never reaches the fetch."""
    try:
        holders = [backend for backend in backends().values() if hasattr(backend, "fetched")]
        if not holders:
            return
        from trid3nt.settings.reader import setting

        if not setting("DISPLAY_FETCHED"):
            return
        for backend in holders:
            backend.fetched(spec, params, layer, visualize=visualize, purpose=purpose)
    except Exception as exc:  # noqa: BLE001 - a display never fails the fetch it shows
        logger.warning("display: fetched data of %s not shown (%s)", getattr(spec, "name", "?"), exc)
        _warned("DISPLAY_FETCHED_FAILED", getattr(spec, "name", "?"))


def write_view(run_id: str, source: Any, *, name: str | None = None, root: str | Path | None = None) -> str | None:
    """Draw ``source`` as a PNG into ``runs/<run_id>/views/<name>.png`` -> its uri, or ``None`` when it did not land.

    BEST-EFFORT: a view that cannot be drawn or written never fails the run it records."""
    try:
        row = source.model_dump(mode="json") if hasattr(source, "model_dump") else dict(source)
        label = _UNSAFE.sub("_", str(name or row.get("layer_id") or row.get("name") or row.get("title") or "view"))
        painter = next((backend for backend in backends().values() if hasattr(backend, "image")), None)
        if painter is None:
            return None
        png = painter.image(row, root=root)
        from trid3nt.store import objects as storage

        bucket = storage.runs_bucket()
        key = f"{run_id}/views/{label.strip('_') or 'view'}.png"
        storage.client().put_object(Bucket=bucket, Key=key, Body=png, ContentType="image/png")
        return f"s3://{bucket}/{key}"
    except Exception as exc:  # noqa: BLE001 - a view never fails the run
        logger.warning("run %s: view not written (%s)", run_id, exc)
        _warned("VIEW_NOT_WRITTEN", str(name or "view"))
        return None


def _warned(code: str, subject: str) -> None:
    from trid3nt.workspace import runs

    runs.record("warning", code, subject)
