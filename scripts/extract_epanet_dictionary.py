#!/usr/bin/env python3
"""Extract the EPANET input dictionary out of the EPANET 2.2 User Manual's Appendix C.2.

The manual's ``input_keywords.rst`` at the release the worker carries is the engine's own
statement of its ``.inp`` surface. ``keywords`` are the rows of the four keyword sections
([OPTIONS], [TIMES], [REPORT], [ENERGY]); ``sections`` are the entity tables kept as the
manual states them. An unreadable table row refuses; a default is read only where the prose
spells one literal. The authored ``inputs`` section is written back beside the fresh rows.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: The EPANET release the worker carries (``workers/epanet/Dockerfile`` EPANET_VERSION); the manual is that release's own.
EPANET_REF = "2.2.0"

_URL = ("https://raw.githubusercontent.com/USEPA/EPANET2.2/{ref}/User_Manual/docs/input_keywords.rst")
_AGENT = {"User-Agent": "trid3nt-epanet-dictionary"}

#: The sections whose lines are ``KEYWORD value`` and so become dictionary keywords.
KEYWORD_SECTIONS: tuple[str, ...] = ("OPTIONS", "TIMES", "REPORT", "ENERGY")

#: What a bare ENERGY choice's value is, per the manual's remark c: a price and an efficiency are numbers, a pattern an ID.
_ENERGY_VALUE = {"PRICE": "REAL", "PATTERN": "STRING", "EFFIC": "REAL"}

_HEADER = re.compile(r"^\[([A-Z]+)\]$")
_LABEL = re.compile(r"^\*\*(\w+):\*\*$")
_DEFAULT = re.compile(
    r"\bdefault(?: flow units| value| selection| choice)? (?:is|are) \*{0,2}[\"“]?([A-Za-z0-9+-]+(?:\.[0-9]+)?)[\"”]?\*{0,2}(?=\.(?:\s|$)|\s*$)",
    re.IGNORECASE)


def module_input_dir() -> Path:
    """Where the committed module input lives."""
    return (Path(__file__).resolve().parents[1] / "trid3nt" / "workflows" / "epanet" / "modules" / "module_input")


def fetch_manual(ref: str = EPANET_REF) -> str:
    """The pinned release's ``input_keywords.rst`` text."""
    request = urllib.request.Request(_URL.format(ref=ref), headers=_AGENT)
    with urllib.request.urlopen(request) as response:
        return response.read().decode("utf-8")


def split_sections(text: str) -> dict[str, list[str]]:
    """Each ``[SECTION]`` of the manual -> its body lines, cut at the page break that follows its example."""
    lines = text.splitlines()
    found: dict[str, list[str]] = {}
    for at, line in enumerate(lines):
        header = _HEADER.match(line)
        if header is None or at + 1 >= len(lines) or not lines[at + 1].startswith("---"):
            continue
        body: list[str] = []
        for later in lines[at + 2:]:
            if later.startswith(".. raw::") or _HEADER.match(later):
                break
            body.append(later)
        found[header.group(1)] = body
    if not found:
        raise ValueError("the manual text holds no [SECTION] header")
    return found


def split_blocks(body: list[str]) -> dict[str, list[str]]:
    """A section's body -> its labelled blocks (Purpose, Format, Definitions, Remarks, Example), keyed by lower-cased label."""
    blocks: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in body:
        label = _LABEL.match(line.strip())
        if label is not None and not line.startswith(" "):
            word = label.group(1).lower()
            current = blocks.setdefault("format" if word == "formats" else word, [])
        elif current is not None:
            current.append(line)
    return blocks


def _prose(lines: list[str]) -> str:
    text = re.sub(r":math:`([^`]*)`", r"\1", " ".join(lines).replace("**", "").replace("*", ""))
    return re.sub(r"\s+", " ", text.replace("|", " ")).strip()


def _paragraphs(lines: list[str]) -> list[str]:
    paragraphs: list[list[str]] = [[]]
    for line in lines:
        if line.strip():
            paragraphs[-1].append(line)
        elif paragraphs[-1]:
            paragraphs.append([])
    return [" ".join(text.strip() for text in paragraph) for paragraph in paragraphs if paragraph]


def table_rows(lines: list[str]) -> list[list[str]]:
    """The cells of the first RST simple table among ``lines``; a continuation row (empty first cell) joins the row above."""
    borders = [at for at, line in enumerate(lines) if re.fullmatch(r"\s*=+( +=+)*\s*", line)]
    if len(borders) < 2:
        raise ValueError("the format block holds no simple table")
    top = lines[borders[0]]
    starts = [match.start() for match in re.finditer(r"=+", top)]
    rows: list[list[str]] = []
    for line in lines[borders[0] + 1:borders[-1]]:
        if not line.strip() or re.fullmatch(r"[\s-]+", line):
            continue
        cells = [line[start:(starts[at + 1] if at + 1 < len(starts) else None)].strip().replace("**", "").replace("*", "")
                 for at, start in enumerate(starts)]
        if not cells[0] and rows:
            rows[-1] = [f"{old}{'' if not old or old.endswith('/') else ' '}{new}".strip()
                        for old, new in zip(rows[-1], cells)]
        else:
            rows.append(cells)
    return rows


def _defined(blocks: dict[str, list[str]]) -> dict[str, str]:
    """The Definitions paragraphs by the keyword each opens with."""
    found: dict[str, str] = {}
    last = ""
    for paragraph in _paragraphs(blocks.get("definitions", [])):
        opened = re.match(r"\*\*([A-Z][A-Z -]*[A-Z])\*{1,2}\s", paragraph)
        if opened is not None and opened.group(1) not in found:
            last = opened.group(1)
            found[last] = _prose([paragraph])
        elif last:
            found[last] = f"{found[last]} {_prose([paragraph])}"
    return found


def _default(help_text: str) -> str | None:
    hit = _DEFAULT.search(help_text)
    return None if hit is None else hit.group(1)


def _kind(section: str, name: str, spec: str, extra: str) -> tuple[str, list[str]]:
    """The dictionary type word and the choices a table row's value cells state, or the refusal naming the row."""
    lowered = spec.lower()
    if re.search(r"(?:node|link)1 (?:node|link)2 \.\.\.$", spec) or lowered in ("id", "filename", "value (units)", "value (am/pm)"):
        return "STRING", []
    if lowered == "value":
        return "REAL", []
    if re.fullmatch(r"[A-Z-]+(?:/[A-Z-]+)+", spec):
        choices = list(dict.fromkeys(spec.split("/")))
        return "STRING", [] if extra else choices
    raise ValueError(f"[{section}] {name}: cannot read the value cell {spec!r}")


def _typed_default(raw: str, kind: str, choices: list[str]) -> object | None:
    """The default as the row's type holds it, or ``None`` where it is not one this row can state."""
    if choices:
        return raw.upper() if raw.upper() in choices else None
    if kind == "REAL":
        try:
            return float(raw)
        except ValueError:
            return None
    return raw


def keyword_rows(section: str, body: list[str]) -> tuple[list[dict[str, object]], list[str]]:
    """The dictionary rows of one keyword section and the table rows it does not expose."""
    blocks = split_blocks(body)
    purpose = _prose(blocks.get("purpose", []))
    defined = _defined(blocks)
    rows: list[dict[str, object]] = []
    unexposed: list[str] = []
    for cells in table_rows(blocks["format"]):
        name, second, third = (cells + ["", "", ""])[:3]
        if section == "ENERGY":
            if name == "GLOBAL":
                for choice in next(cell for cell in cells if "/" in cell).split("/"):
                    kind = _ENERGY_VALUE.get(choice)
                    if kind is None:
                        raise ValueError(f"[ENERGY] GLOBAL {choice}: no value type in the manual")
                    rows.append(_row(section, f"GLOBAL {choice}", kind, [], _energy_help(blocks, choice, purpose)))
            elif name == "DEMAND":
                rows.append(_row(section, "DEMAND CHARGE", "REAL", [], _energy_help(blocks, "DEMAND CHARGE", purpose)))
            else:
                unexposed.append(f"[{section}] {name} {second} {third}".strip())
            continue
        if name.lower() == "parameter":
            unexposed.append(f"[{section}] parameter {second} {third}".strip())
            continue
        kind, choices = _kind(section, name, second, third)
        text = defined.get(name) or purpose
        if third and "/" in second:
            text = f"{text} Takes {second.replace('/', ', ')} {third}."
        raw = _default(text)
        default = None if raw is None else _typed_default(raw, kind, choices)
        rows.append(_row(section, name, kind, choices, text, default))
    return rows, unexposed


def _energy_help(blocks: dict[str, list[str]], choice: str, purpose: str) -> str:
    remark = _prose(blocks.get("remarks", []))
    hit = re.search(rf"{re.escape(choice)} = ([^,.]*?)(?:,| - | [A-Z]+ =|\. |$)", remark)
    return f"{purpose} {choice.title()}: {hit.group(1).strip()}." if hit else purpose


def _row(section: str, name: str, kind: str, choices: list[str], text: str, default: object | None = None
         ) -> dict[str, object]:
    row: dict[str, object] = {
        "keyword": name,
        "identifier": f"{section}_{re.sub(r'[^A-Z0-9]+', '_', name)}",
        "type": kind, "size": 1, "unbounded": False, "help": text,
        "rubrique": [section], "is_file": False, "mandatory": False}
    if default is not None:
        row["default"] = default
    if choices:
        row["choices"] = choices
    return row


def section_rows(blocks_by_section: dict[str, list[str]]) -> dict[str, dict[str, object]]:
    """The entity sections as the manual states them: purpose, the format lines and the remarks."""
    found: dict[str, dict[str, object]] = {}
    for section, body in blocks_by_section.items():
        if section in KEYWORD_SECTIONS:
            continue
        blocks = split_blocks(body)
        found[section] = {
            "purpose": _prose(blocks.get("purpose", [])),
            "format": [line.strip().replace("**", "").replace("*", "") for line in blocks.get("format", []) if line.strip()],
            "remarks": _paragraphs(blocks.get("remarks", [])),
        }
    return found


def build(text: str) -> tuple[list[dict[str, object]], dict[str, dict[str, object]], list[str]]:
    """The manual text -> (keyword rows, entity sections, unexposed table rows)."""
    sections = split_sections(text)
    missing = [name for name in KEYWORD_SECTIONS if name not in sections]
    if missing:
        raise ValueError(f"the manual holds no section {missing}")
    rows: list[dict[str, object]] = []
    unexposed: list[str] = []
    for name in KEYWORD_SECTIONS:
        found, skipped = keyword_rows(name, sections[name])
        rows += found
        unexposed += skipped
    for field in ("identifier", "keyword"):
        seen = [row[field] for row in rows]
        if len(set(seen)) != len(seen):
            raise ValueError(f"the manual spells a {field} twice")
    return rows, section_rows(sections), unexposed


def extract(dest: Path, text: str | None = None, ref: str = EPANET_REF) -> dict[str, int]:
    """Write ``epanet.json`` into ``dest`` -> counts.

    The fresh rows take ``module``, ``engine``, ``keywords``, ``sections`` and ``unexposed``;
    every other key the committed file carries (the authored ``inputs``) stays."""
    text = fetch_manual(ref) if text is None else text
    rows, sections, unexposed = build(text)
    dest.mkdir(parents=True, exist_ok=True)
    committed = module_input_dir() / "epanet.json"
    doc = json.loads(committed.read_text()) if committed.is_file() else {}
    doc.update({
        "module": "epanet",
        "engine": {"name": "EPANET", "version": ref, "source": _URL.format(ref=ref),
                   "source_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()},
        "keywords": rows, "sections": sections, "unexposed": unexposed})
    (dest / "epanet.json").write_text(json.dumps(doc, indent=2) + "\n")
    return {"keywords": len(rows), "sections": len(sections), "unexposed": len(unexposed)}


def main() -> int:
    counts = extract(module_input_dir())
    print(json.dumps(counts, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
