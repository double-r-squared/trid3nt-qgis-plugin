"""The run gate's sheet: the filled sheet a run is held on, and the unstated keywords a held input offers.

``fill_sheet`` fills the engine's sheet against what the run holds and asks the run gate once; ``ask_unstated``
takes each offer a held input makes for a keyword nothing states and says so as a warning."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Mapping

from trid3nt.inputs.review import confirm_run, warn

from .sheet import Sheet, fill_coupled, filled_by
from .sheet import fill as fill_slots

__all__ = ["ask_unstated", "fill_sheet"]

logger = logging.getLogger(__name__)


async def _review(fill: Callable[[Mapping[str, Any], Mapping[str, Any]], Any],
                  params: Mapping[str, Any], *, workflow: str, title: str) -> Sheet:
    """Fill the sheet and ask the run gate once -> the sheet the run proceeds on.

    Inside a managed case script the one run gate is asked at the script, so nothing is asked here."""
    sheet = await fill(dict(params), {})
    from .script import current

    if (capture := current()) is not None and capture.managed:
        return sheet
    await confirm_run(f"Run {workflow}?", details=[*([title] if title else []),
                                                   *(f"{name} = {value}" for name, value in sorted(params.items())
                                                     if isinstance(value, (int, float, str, bool))),
                                                   f"{len(sheet.filled)} keywords set, {len(sheet.required())} required still open"])
    return sheet


def _source_of(asked: Mapping[str, list[str]], name: str) -> str:
    return next(source for source, held in asked.items() if name in held)


async def ask_unstated(*, steering: type, produced: Mapping[str, Any], stated: Mapping[str, Any],
                       keywords: Mapping[str, Any], workflow: str) -> dict[str, Any]:
    """The keywords a held input offers for a keyword the run leaves unstated -> ``keywords`` unchanged.

    A keyword the input also fills is taken at that value and warned as derived; a keyword with no offer is left to
    refuse by name where the deck reads it, and is never assumed."""
    asked = {source: [name for name in names if stated.get(name) is None]
             for source, names in steering.ASKED.items() if produced.get(source) is not None}
    asked = {source: names for source, names in asked.items() if names}
    if not asked:
        return dict(keywords)
    offers = {name: value for source, name, value in filled_by(steering, produced, only=tuple(asked))
              if name in asked[source]}
    for name, value in offers.items():
        slot = steering.slot(name)
        warn(f"{slot.keyword} = {value:.4g} {slot.unit or ''}".rstrip()
             + f", derived from {_source_of(asked, name)}: nothing states it.",
             hint=f"State {slot.keyword} on the run to use another value.")
    return dict(keywords)


async def fill_sheet(*, engine: str, floor: Callable[[type, Mapping[str, Any]], tuple[dict[str, Any], dict[str, dict[str, Any]]]],
                     steering: type, produced: Mapping[str, Any], params: Mapping[str, Any],
                     settled: Mapping[str, Any] | None = None, workflow: str, title: str,
                     keywords: Mapping[str, Any],
                     compose: Callable[[Sheet, Mapping[str, Mapping[str, Any]], Mapping[str, Any]], Sheet] | None = None,
                     write: Callable[[Sheet], Any] | None = None) -> Sheet:
    """Set the body's slots against what the run holds -> the sheet, HELD on the run gate.

    ``floor`` is the engine's routing of the raw ``keywords`` onto its bodies: the carrier's
    values are filled last and therefore beat a template value, and each coupled module's
    are merged onto that body's deck by ``compose`` (the engine's own composition, given the
    sheet, the coupled floor and the values held) or, where the engine states none, as written.
    ``write`` writes and checks the deck of the sheet the gate is asked on."""
    own, coupled = floor(steering, keywords)

    async def fill(values: Mapping[str, Any], edits: Mapping[str, Any]) -> Sheet:
        # A composite may read fetched data at the fill, so the fill runs off the loop.
        sheet = await asyncio.to_thread(
            fill_slots, steering, template=workflow, produced=dict(produced),
            params=dict(values), settled=settled, **{**own, **edits})
        if coupled and compose is not None:
            held = {**produced, **values,
                    **{name: row.value for name, row in sheet.filled.items()}}
            sheet = await asyncio.to_thread(compose, sheet, coupled, held)
        elif coupled:
            # After the fill: the coupled decks are what the carrier's coupling composite wrote into the sheet's files.
            sheet = fill_coupled(sheet, coupled)
        if write is not None:
            # The deck is written and its staged directory checked before the gate is asked, so a yes is followed by the solve alone.
            await write(sheet)
        return sheet

    sheet = await _review(fill, params, workflow=workflow, title=title)
    logger.info("%s sheet filled: %s states %d keywords, %d open (%d required)",
                engine, sheet.body.__name__, len(sheet.filled),
                len(sheet.open()), len(sheet.required()))
    return sheet
