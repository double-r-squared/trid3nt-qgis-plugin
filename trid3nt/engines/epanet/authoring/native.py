"""A network's ``.inp`` read for its section tables and its keyword sections written under stated values.

The file is the model: an override rewrites only the lines a stated keyword names and leaves every
other byte of the supplied network as it was.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

from ....runtime.module import Slot, load_module_input
from ..errors import EpanetError
from ..modules.module import module_input_dir

__all__ = ["held", "keyword_slots", "override", "read_network", "sections", "tokens"]

_HEADER = re.compile(r"^\s*\[([A-Za-z]+)\]")


def tokens(line: str) -> list[str]:
    """One line's words with its ``;`` comment dropped."""
    return line.split(";", 1)[0].split()


def sections(text: str) -> dict[str, list[list[str]]]:
    """Every ``[SECTION]`` of the file -> its data lines as word lists, under the upper-cased section name.

    A section the file spells twice joins; a line before the first header belongs to no section."""
    found: dict[str, list[list[str]]] = {}
    current: str | None = None
    for line in text.splitlines():
        header = _HEADER.match(line)
        if header is not None:
            current = header.group(1).upper()
            found.setdefault(current, [])
        elif current is not None:
            words = tokens(line)
            if words:
                found[current].append(words)
    return found


def keyword_slots() -> dict[str, Slot]:
    """The dictionary's keyword rows by identifier."""
    return dict(load_module_input("epanet", directory=module_input_dir()))


def _section_of(slot: Slot) -> str:
    return slot.rubrique[0]


def _key(slot: Slot) -> list[str]:
    return slot.keyword.upper().split()


def _typed(slot: Slot, words: list[str]) -> Any:
    text = " ".join(words)
    if slot.type == "REAL" and len(words) == 1:
        try:
            return float(words[0])
        except ValueError:
            return text
    return text


def held(text: str) -> dict[str, Any]:
    """The keyword values the file itself states, by identifier; a keyword the file leaves unstated is absent."""
    found = sections(text)
    values: dict[str, Any] = {}
    for identifier, slot in keyword_slots().items():
        key = _key(slot)
        rows = [words[len(key):] for words in found.get(_section_of(slot), [])
                if [word.upper() for word in words[:len(key)]] == key and len(words) > len(key)]
        if rows:
            values[identifier] = _typed(slot, [word for row in rows for word in row])
    return values


def _spelled(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def override(text: str, stated: Mapping[str, Any]) -> str:
    """The file's text with each stated keyword's lines replaced by one line stating it.

    A keyword the file never states is appended to its section, and a section the file lacks is added
    before ``[END]``; every other line is kept."""
    if not stated:
        return text
    slots = keyword_slots()
    unknown = [name for name in stated if name not in slots]
    if unknown:
        raise EpanetError(f"{unknown[0]} is not a keyword of the EPANET dictionary.",
                          error_code="EPANET_KEYWORD_UNKNOWN")
    by_section: dict[str, list[Slot]] = {}
    for identifier in stated:
        by_section.setdefault(_section_of(slots[identifier]), []).append(slots[identifier])

    def lines_for(section: str) -> list[str]:
        return [f"{' '.join(_key(slot))} {_spelled(stated[slot.identifier])}" for slot in by_section[section]]

    def dropped(section: str, line: str) -> bool:
        words = [word.upper() for word in tokens(line)]
        return any(words[:len(_key(slot))] == _key(slot) for slot in by_section[section])

    out: list[str] = []
    current: str | None = None
    done: set[str] = set()

    def flush() -> None:
        if current in by_section and current not in done:
            done.add(current)
            at = len(out)
            while at > 0 and not out[at - 1].strip():
                at -= 1
            out[at:at] = lines_for(current)

    for line in text.splitlines():
        header = _HEADER.match(line)
        if header is not None:
            flush()
            current = header.group(1).upper()
            if current == "END":
                for section in by_section:
                    if section not in done and section not in sections(text):
                        done.add(section)
                        out += [f"[{section}]", *lines_for(section), ""]
        elif current in by_section and dropped(current, line):
            continue
        out.append(line)
    flush()
    if "END" not in sections(text):
        for section in by_section:
            if section not in done:
                done.add(section)
                out += ["", f"[{section}]", *lines_for(section)]
    return "\n".join(out) + "\n"


def read_network(path: Path) -> Any:
    """The ``.inp`` parsed by WNTR, or the refusal that names why it could not be."""
    import wntr

    try:
        return wntr.network.WaterNetworkModel(str(path))
    except Exception as exc:  # noqa: BLE001 -- WNTR raises plain exceptions for a malformed section
        raise EpanetError(f"WNTR could not read {path.name}: {type(exc).__name__}: {exc}",
                          error_code="EPANET_INPUT_UNREAD") from exc
