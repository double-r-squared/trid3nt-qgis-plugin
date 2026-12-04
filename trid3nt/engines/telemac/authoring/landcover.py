"""The land-cover table's row at each mesh node.

The table is keyed by the classification the land-cover layer states (its units stamp, set by the source that produced it), then by class code.
A layer stating no classification, or one with no table, refuses: a code read against another classification's table is the wrong class.
"""

from __future__ import annotations

from typing import Any, Mapping

from trid3nt.inputs.layer_fields import layer_field
from ....runtime.module import SlotRefused

__all__ = ["landcover_rows"]


def landcover_rows(layer: Any, lonlat: Any, table: Mapping[str, Mapping[Any, Any]],
                   unmapped: Any) -> list[tuple[Any, ...]]:
    """The table row at each node for the class under it, else the ``unmapped`` row; ``table`` maps a classification to its classes."""
    from trid3nt.mesh.shared.nodes import sample_layer_at_nodes

    classification = layer_field(layer, "units")
    if not classification:
        raise SlotRefused(
            "the land cover states no classification (its layer carries no units stamp), so its class codes "
            f"cannot be read against a curve-number and roughness table; the tables are for {_known(table)}. "
            "Use a land cover from a source that states its classification, such as fetch_landcover (NLCD).")
    classes = table.get(str(classification))
    if classes is None:
        raise SlotRefused(
            f"no curve-number table for {classification} land cover; the tables are for {_known(table)}. "
            "Use an NLCD land cover (fetch_landcover).")
    rows = {int(code): tuple(row) for code, row in dict(classes).items()}
    return [rows.get(int(round(float(code))), tuple(unmapped))
            for code in sample_layer_at_nodes(layer, lonlat, interp="nearest")]


def _known(table: Mapping[str, Any]) -> str:
    return ", ".join(sorted(table))
