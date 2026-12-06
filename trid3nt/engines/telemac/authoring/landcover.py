"""The land-cover table's row at each mesh node.

The table is keyed by the classification the land-cover layer states (its units stamp, set by the source that produced it), then by class code.
A layer stating no classification, or one with no table, refuses: a code read against another classification's table is the wrong class.
A node on a class the table has no row for refuses by code and node count unless the run states the row, which is then the run's own.
"""

from __future__ import annotations

from typing import Any, Mapping

from trid3nt.inputs.layer_fields import layer_field
from ....runtime.module import SlotRefused
from ..errors import TelemacError

__all__ = ["landcover_rows"]


def landcover_rows(layer: Any, lonlat: Any, table: Mapping[str, Mapping[Any, Any]],
                   unmapped: Any = None) -> list[tuple[Any, ...]]:
    """The table row at each node for the class under it; ``table`` maps a classification to its classes and ``unmapped`` is the row the run states for any class outside it."""
    import math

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
    # Holes stay NaN: filling one with the mean of the other codes names a class nothing observed. A NaN node reads as the nodata class 0.
    codes = [0 if not math.isfinite(float(code)) else int(round(float(code)))
             for code in sample_layer_at_nodes(layer, lonlat, interp="nearest", fill_holes=False)]
    absent = sorted({code for code in codes if code not in rows})
    if not absent:
        return [rows[code] for code in codes]
    if unmapped is None:
        raise TelemacError(
            "the land cover has no roughness row for "
            + ", ".join(f"class {code} under {codes.count(code)} node{'' if codes.count(code) == 1 else 's'}"
                        for code in absent)
            + f" in the {classification} table. No source states one, so none is assumed: state the row the run "
            "takes for them as unmapped=(curve number, Manning n, label) on the infiltration.",
            error_code="TELEMAC_LANDCOVER_CLASS_UNSTATED")
    stated = tuple(unmapped)
    if len(stated) != 3 or not 0.0 < float(stated[0]) <= 100.0 or not float(stated[1]) > 0.0:
        raise SlotRefused(
            f"unmapped {unmapped!r} is no row: it states (curve number in (0, 100], Manning n above 0, label).")
    from trid3nt.inputs.run_notes import journal_note

    journal_note(
        f"land cover classes {', '.join(str(code) for code in absent)} take the row stated by the run - curve number "
        f"{float(stated[0]):g}, Manning n {float(stated[1]):g}, {stated[2]} - which is the run's own, not a cited table's.")
    return [rows.get(code, stated) for code in codes]


def _known(table: Mapping[str, Any]) -> str:
    return ", ".join(sorted(table))
