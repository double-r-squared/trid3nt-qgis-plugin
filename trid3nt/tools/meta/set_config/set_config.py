"""``set_config`` - change one changeable setting, for the user or for the next run, after the person answers yes to it.

Find a setting and its range with search("settings", ...). ``scope="user"`` writes the person's settings file and holds until reset. ``scope="run"`` binds the session's next run only. ``reset=True`` drops the value so the default stands. A value outside the entry's range refuses before anything is asked, and the question shows the name, the value in force, the new value and the scope.
"""

from __future__ import annotations

import asyncio
from typing import Any

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.inputs.review import UserDeclinedError
from trid3nt.inputs.review import gate
from trid3nt.settings import (
    entry, refuse_person_only, resolve, session_run, state_session_run, typed, user_values, write_user)
from trid3nt.tools import register_tool
from trid3nt.runtime.module import SlotRefused

__all__ = ["SettingDeclinedError", "set_config"]

_SCOPES = ("user", "run")


class SettingDeclinedError(UserDeclinedError):
    """The person answered no to a setting change."""

    error_code: str = "USER_INPUT_CANCELLED"

    def __init__(self, name: str) -> None:
        super().__init__(
            f"the change to setting {name} was declined; nothing changed.",
            f"The user answered no to the change of setting {name}. Nothing changed.")


@register_tool(
    AtomicToolMetadata(name="set_config", ttl_class="live-no-cache"),

)
async def set_config(name: str, value: float | int | str | bool | None = None,
                     scope: str = "user", reset: bool = False) -> dict[str, Any]:
    """Change one setting - for the user, or for the session's next run - once the person answers yes to it.

    ROUTING: the user asks to change a changeable judgment the system carries (how far a hole is filled, how large a merge may be,
    how long a card waits). Find the name and range with `search("settings", "fill distance")`.
    Never states a physics value: a setting is a limit or a method, and a value outside its range refuses.

    Args:
        name: The setting's name as help lists it (FILL_MAX_DISTANCE).
        value: The new value; omit with reset=True.
        scope: "user" writes the person's settings file and holds until reset; "run" binds the session's next run only.
        reset: True drops the value at that scope so the next level down (the default for "user") stands.

    Returns the setting, its previous and new value at that scope, and where it was written."""
    scope = str(scope or "").strip().lower()
    if scope not in _SCOPES:
        raise SlotRefused(f"scope is one of {', '.join(_SCOPES)}; got {scope!r}.")
    slot = entry(name)
    ident = slot.identifier
    if not reset and value is None:
        raise SlotRefused(f"{ident} needs a value, or reset=True to drop it.")
    if scope == "run":
        refuse_person_only(ident)
    new = None if reset else typed(slot, value)
    was = resolve(ident)
    shown = new if not reset else f"default {slot.engine_default}"
    answer = await gate(
        f"{'Reset' if reset else 'Set'} {ident} for {scope}: {was[0]} ({was[1]}) -> {shown}? {slot.desc}", always=True)
    if answer != "yes":
        raise SettingDeclinedError(ident)
    final = new
    if scope == "user":
        previous = user_values().get(ident)
        where = str(await asyncio.to_thread(write_user, ident, final))
    else:
        from trid3nt.render.emission import current_emitter

        session = current_emitter().session_id
        previous = session_run(session).get(ident)
        state_session_run(session, ident, final)
        where = f"session {session}, its next run"
    return {"name": ident, "scope": scope, "previous": previous, "value": final,
            "in_force": resolve(ident)[0], "written_to": where}
