"""One typed check over the staged run directory, before it leaves the daemon.

A network the engine cannot solve otherwise surfaces as an error number inside the worker. Every clause
reads the staged ``.inp`` the way the engine does and refuses by name: what the tables reference, what
the network is anchored on, which engine release reads its sections, and the coordinate frame a map
publish would stand on.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..errors import EpanetError
from . import native
from .native import tokens

logger = logging.getLogger("trid3nt.workflows.epanet.authoring.staged_check")

__all__ = ["check_staged_run"]

#: Sections the 2.3 release added; the pinned 2.2 engine does not read them.
_RELEASE_2_3_SECTIONS = ("LEAKAGE",)

_NODE_TABLES = ("JUNCTIONS", "RESERVOIRS", "TANKS")
_LINK_TABLES = ("PIPES", "PUMPS", "VALVES")

#: The valve type whose setting is a curve ID.
_CURVE_VALVE = "GPV"


def _refuse(code: str, message: str) -> None:
    raise EpanetError(message, error_code=f"EPANET_{code}")


def _ids(found: Mapping[str, list[list[str]]], tables: Sequence[str], kind: str) -> set[str]:
    seen: set[str] = set()
    for table in tables:
        for words in found.get(table, []):
            if words[0] in seen:
                _refuse("DUPLICATE_ID", f"the {kind} ID {words[0]!r} is stated twice in [{table}] or an earlier {kind} table.")
            seen.add(words[0])
    return seen


def _pattern_ids(found: Mapping[str, list[list[str]]]) -> set[str]:
    return {words[0] for words in found.get("PATTERNS", [])}


def _curve_ids(found: Mapping[str, list[list[str]]]) -> set[str]:
    return {words[0] for words in found.get("CURVES", [])}


def _anchored(found: Mapping[str, list[list[str]]]) -> None:
    if not found.get("RESERVOIRS") and not found.get("TANKS"):
        _refuse("NO_FIXED_GRADE_NODE",
                "the network has no reservoir and no tank: with no fixed-grade node nothing sets a head, "
                "so the engine stops with its error 224. State a [RESERVOIRS] or [TANKS] row.")


def _endpoints(found: Mapping[str, list[list[str]]], nodes: set[str]) -> None:
    for table in _LINK_TABLES:
        for words in found.get(table, []):
            for end in words[1:3]:
                if end not in nodes:
                    _refuse("LINK_ENDPOINT_MISSING",
                            f"[{table}] link {words[0]!r} ends at node {end!r}, which no [JUNCTIONS], "
                            "[RESERVOIRS] or [TANKS] row states.")


def _references(found: Mapping[str, list[list[str]]], nodes: set[str], links: set[str]) -> None:
    patterns, curves = _pattern_ids(found), _curve_ids(found)

    def need(pool: set[str], name: str, where: str, kind: str) -> None:
        if name not in pool:
            _refuse("REFERENCE_UNRESOLVED", f"{where} names the {kind} {name!r}, which the file does not state.")

    for words in found.get("JUNCTIONS", []):
        if len(words) > 3:
            need(patterns, words[3], f"[JUNCTIONS] {words[0]}", "pattern")
    for words in found.get("RESERVOIRS", []):
        if len(words) > 2:
            need(patterns, words[2], f"[RESERVOIRS] {words[0]}", "pattern")
    for words in found.get("TANKS", []):
        if len(words) > 7:
            need(curves, words[7], f"[TANKS] {words[0]}", "curve")
    for words in found.get("DEMANDS", []):
        if len(words) > 2:
            need(patterns, words[2], f"[DEMANDS] {words[0]}", "pattern")
    for words in found.get("PUMPS", []):
        pairs = list(zip(words[3::2], words[4::2]))
        for key, value in pairs:
            if key.upper() == "HEAD":
                need(curves, value, f"[PUMPS] {words[0]}", "curve")
            elif key.upper() == "PATTERN":
                need(patterns, value, f"[PUMPS] {words[0]}", "pattern")
    for words in found.get("VALVES", []):
        if len(words) > 5 and words[4].upper() == _CURVE_VALVE:
            need(curves, words[5], f"[VALVES] {words[0]}", "curve")
    for words in found.get("CONTROLS", []):
        upper = [word.upper() for word in words]
        if upper[:1] == ["LINK"] and len(words) > 1:
            need(links, words[1], "[CONTROLS]", "link")
        if "NODE" in upper[:-1]:
            need(nodes, words[upper.index("NODE") + 1], "[CONTROLS]", "node")


def _release(found: Mapping[str, list[list[str]]]) -> None:
    for section in _RELEASE_2_3_SECTIONS:
        if section in found:
            _refuse("LEAKAGE_UNSUPPORTED",
                    f"the file states [{section}], a section the EPANET 2.3 release added; the pinned 2.2.0 "
                    "engine does not read it.")


def _hydraulics(found: Mapping[str, list[list[str]]], rundir: Path) -> None:
    for words in found.get("OPTIONS", []):
        if [word.upper() for word in words[:2]] == ["HYDRAULICS", "USE"]:
            name = words[2] if len(words) > 2 else ""
            if not name or not (rundir / name).is_file():
                _refuse("HYDRAULICS_FILE_UNSTAGED",
                        f"[OPTIONS] HYDRAULICS USE names {name!r}, which the run does not stage; "
                        "a hydraulics file is a staged input or the keyword is not used.")


def _frame(found: Mapping[str, list[list[str]]], nodes: set[str], epsg: int | None, georeferenced: bool) -> None:
    """A map is a claim about where the nodes are; the file states no CRS, so one is stated or degrees are."""
    backdrop = {words[0].upper(): [word.upper() for word in words[1:]] for words in found.get("BACKDROP", [])}
    degrees = backdrop.get("UNITS") == ["DEGREES"]
    if epsg is None and not degrees:
        if georeferenced:
            _refuse("NETWORK_CRS_UNSTATED",
                    "the run places the network on a map and the file states no coordinate system: state its "
                    "EPSG code, or [BACKDROP] UNITS DEGREES for longitude/latitude coordinates.")
        return
    if epsg is not None and degrees and epsg != 4326:
        _refuse("NETWORK_CRS_CONFLICT",
                f"the run states EPSG:{epsg} and the file's [BACKDROP] UNITS says DEGREES.")
    placed = {words[0]: words[1:3] for words in found.get("COORDINATES", []) if len(words) >= 3}
    absent = sorted(nodes - set(placed))
    if absent:
        _refuse("COORDINATES_MISSING", f"{len(absent)} node(s) have no [COORDINATES] row, the first {absent[0]!r}.")
    if degrees or epsg == 4326:
        for node, (x, y) in placed.items():
            try:
                lon, lat = float(x), float(y)
            except ValueError:
                _refuse("COORDINATES_UNREAD", f"[COORDINATES] {node!r} states {x!r} {y!r}, which is not a pair of numbers.")
            if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                _refuse("COORDINATES_OUT_OF_RANGE",
                        f"[COORDINATES] {node!r} is {lon} {lat}, outside longitude/latitude.")


def _units(found: Mapping[str, list[list[str]]]) -> None:
    from .native import keyword_slots

    choices = keyword_slots()["OPTIONS_UNITS"].choices
    for words in found.get("OPTIONS", []):
        if words[0].upper() == "UNITS" and len(words) > 1 and words[1].upper() not in choices:
            _refuse("UNITS_UNRECOGNIZED", f"[OPTIONS] UNITS {words[1]!r} is not one of {', '.join(choices)}.")


def check_staged_run(rundir: Path, *, steering: str, inputs: Sequence[Mapping[str, str]] = (),
                     written_by_the_engine: Sequence[str] = (), duration_s: float | None = None,
                     cores: int = 1, epsg: int | None = None, georeferenced: bool = False) -> dict[str, Any]:
    """Read the staged ``steering`` file and refuse, by name, what the engine would stop on or misread."""
    path = rundir / steering
    if not path.is_file():
        _refuse("STAGED_FILE_MISSING", f"the run is dispatched against {steering!r} and the run directory does not hold it.")
    text = path.read_text(encoding="utf-8", errors="replace")
    found = native.sections(text)
    if not found:
        _refuse("INPUT_UNREAD", f"{steering} holds no [SECTION].")
    nodes = _ids(found, _NODE_TABLES, "node")
    links = _ids(found, _LINK_TABLES, "link")
    _release(found)
    _anchored(found)
    _endpoints(found, nodes)
    _references(found, nodes, links)
    _hydraulics(found, rundir)
    _units(found)
    _frame(found, nodes, epsg, georeferenced)
    network = native.read_network(path)
    read = {"nodes": len(nodes), "links": len(links), "wntr_nodes": len(network.node_name_list),
            "wntr_links": len(network.link_name_list)}
    logger.info("epanet staged check ok: %s", read)
    return read
