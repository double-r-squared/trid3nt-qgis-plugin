"""The case layers a slot's own ingestion takes as a named input."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .slots import Slot, ingest_slot

__all__ = ["layers_taking"]


def layers_taking(slot: Slot, name: str,
                  layers: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """``(layer_id, label)`` for each of ``layers`` the slot's own ingestion takes as ``name``.
    Runs the ingestion over each layer, so call it off the loop."""
    taken = []
    for layer in layers:
        try:
            ingest_slot(slot, layer.get("uri") or layer.get("layer_id"), label=name)
        except Exception:  # noqa: BLE001 - a layer the ingestion refuses is not offered
            continue
        taken.append((str(layer.get("layer_id")),
                      str(layer.get("name") or layer.get("layer_id"))))
    return taken
