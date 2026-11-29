#!/usr/bin/env python3
"""Extract the SWMM input dictionary out of the EPA SWMM 5.2.4 solver's own C source.

The engine's keyword tables (``keywords.c`` over the strings of ``text.h``) are its statement of which
sections and keywords it reads; ``project_readOption`` says how each option is read and ``setDefaults``
what the engine holds before the file speaks. A type, a choice list or a default is written only where
those sources state it, and a source shape this reader cannot place refuses by name.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tarfile
import urllib.request
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: The SWMM release the worker carries (``workers/swmm/Dockerfile`` SWMM_VERSION); the source is that tag's own.
SWMM_REF = "5.2.4"

#: SHA-256 of the tag's source archive (``workers/swmm/Dockerfile`` SWMM_SHA256).
SWMM_ARCHIVE_SHA256 = "2671c29306c6e59d94296a0a3f2173dc4e396a3a08ade18ae35dbe111b9af8b8"

_URL = "https://github.com/USEPA/Stormwater-Management-Model/archive/refs/tags/v{ref}.tar.gz"
_AGENT = {"User-Agent": "trid3nt-swmm-dictionary"}

#: The solver source files the dictionary reads, by their path under ``src/solver/`` in the archive.
SOURCE_FILES: tuple[str, ...] = ("keywords.c", "text.h", "enums.h", "infil.h", "project.c", "report.c")

_COMMENT = re.compile(r"//[^\n]*")
_DEFINE = re.compile(r'^\s*#define\s+(\w+)\s+"([^"]*)"', re.MULTILINE)
_TABLE = re.compile(r"char\*\s*(\w+)\[\]\s*=\s*\{(.*?)\};", re.DOTALL)
_ENUM = re.compile(r"enum\s+(\w+)\s*\{(.*?)\};", re.DOTALL)
_TOP_CASE = re.compile(r"^ {6}case (\w+):\s*(?://\s*(.*))?$")
_HOURS = Decimal(3600)


def module_input_dir() -> Path:
    """Where the committed module input lives."""
    return Path(__file__).resolve().parents[1] / "trid3nt" / "workflows" / "swmm" / "modules" / "module_input"


def fetch_source(ref: str = SWMM_REF) -> dict[str, str]:
    """The pinned tag's solver source files by name; a archive whose SHA-256 is not the pin refuses."""
    request = urllib.request.Request(_URL.format(ref=ref), headers=_AGENT)
    with urllib.request.urlopen(request) as response:
        blob = response.read()
    if hashlib.sha256(blob).hexdigest() != SWMM_ARCHIVE_SHA256:
        raise ValueError(f"the v{ref} source archive is not the pinned SHA-256")
    found: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
        for member in archive.getmembers():
            name = member.name.split("/", 1)[-1]
            if name.startswith("src/solver/") and name.removeprefix("src/solver/") in SOURCE_FILES:
                found[name.removeprefix("src/solver/")] = archive.extractfile(member).read().decode("utf-8")
    missing = [name for name in SOURCE_FILES if name not in found]
    if missing:
        raise ValueError(f"the archive holds no solver file {missing}")
    return found


def strings(text_h: str) -> dict[str, str]:
    """Each ``#define NAME "text"`` of ``text.h``."""
    return dict(_DEFINE.findall(text_h))


def word_tables(keywords_c: str, text: dict[str, str]) -> dict[str, list[str]]:
    """Each keyword table of ``keywords.c`` -> its words, the ``text.h`` strings its entries name."""
    tables: dict[str, list[str]] = {}
    for name, body in _TABLE.findall(keywords_c):
        words: list[str] = []
        for entry in (part.strip() for part in body.split(",")):
            if not entry or entry == "NULL":
                continue
            if entry not in text:
                raise ValueError(f"{name}: the entry {entry} names no text.h string")
            words.append(text[entry])
        tables[name] = words
    if not tables:
        raise ValueError("keywords.c holds no keyword table")
    return tables


def enums(*sources: str) -> dict[str, list[str]]:
    """Each ``enum`` of the headers -> its symbols in order."""
    found: dict[str, list[str]] = {}
    for source in sources:
        for name, body in _ENUM.findall(_COMMENT.sub("", source)):
            found[name] = [symbol.strip() for symbol in body.split(",") if symbol.strip()]
    return found


def _function(source: str, signature: str) -> list[str]:
    """The lines of the function whose definition starts at ``signature``, to the closing brace at column 0."""
    lines = source.splitlines()
    start = next((at for at, line in enumerate(lines) if line.startswith(signature)), None)
    if start is None:
        raise ValueError(f"the source defines no {signature}")
    end = next(at for at in range(start + 1, len(lines)) if lines[at] == "}")
    return lines[start:end + 1]


def _defaults(project_c: str) -> dict[str, tuple[str, str]]:
    """``setDefaults``: variable -> (the assigned literal, the line's trailing comment)."""
    found: dict[str, tuple[str, str]] = {}
    for line in _function(project_c, "void setDefaults()"):
        hit = re.match(r"\s+([\w.]+)\s*=\s*(.+?);\s*(?://\s*(.*))?$", line)
        if hit is not None:
            found.setdefault(hit.group(1), (hit.group(2).strip(), (hit.group(3) or "").strip()))
    return found


def _groups(lines: list[str]) -> list[tuple[list[str], list[str], list[str]]]:
    """The top-level ``case`` groups of a switch -> (labels, the comment lines above them, the body)."""
    groups: list[tuple[list[str], list[str], list[str]]] = []
    pending: list[str] = []
    for line in lines:
        label = _TOP_CASE.match(line)
        if label is not None:
            if groups and not groups[-1][2]:
                groups[-1][0].append(label.group(1))
            else:
                groups.append(([label.group(1)], pending, []))
                pending = []
            if label.group(2):
                groups[-1][1].append(label.group(2).strip())
        elif groups and line.startswith("      ") and not line.startswith("       ") and line.strip().startswith("//") \
                and groups[-1][2]:
            pending.append(line.strip().removeprefix("//").strip())
        elif groups:
            groups[-1][2].append(line)
    return groups


def _comment_text(lines: list[str]) -> str:
    cleaned = [re.sub(r"^-+\s*", "", line).strip() for line in lines]
    return re.sub(r"\s+", " ", " ".join(line for line in cleaned if line)).strip()


def _title(label: str) -> str:
    return "".join(part.capitalize() for part in label.split("_"))


def _variable(label: str, body: str, defaults: dict[str, tuple[str, str]]) -> str | None:
    """The engine variable an option stores into: a name its own case line or reader call gives that ``setDefaults`` sets, else its CamelCase name."""
    named = re.findall(rf"case {label}:\s+(\w+)\s*=", body)
    for pattern in (r"getDouble\(s2,\s*&(\w+)\)", r"datetime_strTo(?:Date|Time)\(s2,\s*&(\w+)\)", r"(\w+)\s*=\s*atof\(s2\)"):
        named += re.findall(pattern, body)
    named += [name for name in defaults if name.lower() == _title(label).lower()]
    return next((name for name in named if name in defaults), None)


def _choice_default(symbol: str, table: list[str], enum_lists: dict[str, list[str]]) -> str | None:
    """The word the engine's default symbol selects out of ``table``, by the symbol's place in its enum."""
    if symbol in ("TRUE", "FALSE"):
        index = 1 if symbol == "TRUE" else 0
    else:
        homes = [symbols for symbols in enum_lists.values() if symbol in symbols]
        if len(homes) != 1:
            return None
        index = homes[0].index(symbol)
    return table[index] if index < len(table) else None


def _seconds(seconds: str) -> str:
    total = int(seconds)
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def _row(section: str, word: str, kind: str, choices: list[str], help_text: str, default: object | None) -> dict[str, object]:
    row: dict[str, object] = {
        "keyword": word, "identifier": f"{section}_{re.sub(r'[^A-Z0-9]+', '_', word)}",
        "type": kind, "size": 1, "unbounded": False, "help": help_text,
        "rubrique": [section], "is_file": False, "mandatory": False}
    if default is not None:
        row["default"] = default
    if choices:
        row["choices"] = choices
    return row


def option_rows(files: dict[str, str], tables: dict[str, list[str]]) -> list[dict[str, object]]:
    """The ``[OPTIONS]`` rows: word, type, choices and default as ``project_readOption`` and ``setDefaults`` state them."""
    enum_lists = enums(files["enums.h"], files["infil.h"])
    words = tables["OptionWords"]
    labels = enum_lists["InputOptionType"]
    if len(words) != len(labels):
        raise ValueError("OptionWords and InputOptionType differ in length")
    defaults = _defaults(files["project.c"])
    body_lines = _function(files["project.c"], "int project_readOption(")
    groups = _groups(body_lines[body_lines.index(next(line for line in body_lines if "switch ( k )" in line)) + 1:])
    rows: dict[str, dict[str, object]] = {}
    for found, comments, body_list in groups:
        body = "\n".join(body_list)
        for label in found:
            if label not in labels:
                raise ValueError(f"[OPTIONS] case {label} is no InputOptionType symbol")
            rows[label] = _read_option(label, words[labels.index(label)], body, _comment_text(comments),
                                       tables, enum_lists, defaults)
    missing = [label for label in labels if label not in rows]
    if missing:
        raise ValueError(f"project_readOption holds no case for {missing}")
    return [rows[label] for label in labels]


def _read_option(label: str, word: str, body: str, help_text: str, tables: dict[str, list[str]],
                 enum_lists: dict[str, list[str]], defaults: dict[str, tuple[str, str]]) -> dict[str, object]:
    variable = _variable(label, body, defaults)
    literal, note = defaults.get(variable, ("", "")) if variable else ("", "")
    table_names = re.findall(r"findmatch\(s2,\s*(\w+)\)", body)
    default: object | None = None
    choices: list[str] = []
    if table_names:
        kind = "STRING"
        for name in table_names:
            choices += [choice for choice in tables[name] if choice not in choices]
        default = _choice_default(literal, tables[table_names[0]], enum_lists) if literal else None
    elif label == "COMPATIBILITY":
        kind = "STRING"
        pairs = re.findall(r'strcomp\(s2,\s*"(\d)"\s*\)\s*\)\s*Compatibility\s*=\s*(\w+);', body)
        choices = [number for number, _ in pairs]
        default = next((number for number, symbol in pairs if symbol == literal), None)
    elif "getDouble(" in body or "atof(" in body:
        kind = "REAL"
        scale = Decimal(100) if re.search(rf"{variable}\s*/=\s*100\.0", body) else Decimal(1)
        try:
            default = float(Decimal(literal) * scale) if literal else None
        except ArithmeticError:
            default = None
    elif "atoi(" in body:
        kind = "INTEGER"
        default = int(literal) if re.fullmatch(r"\d+", literal) else None
    elif "datetime_strToTime(" in body or "datetime_strToDate(" in body:
        kind = "STRING"
        if label in ("WET_STEP", "DRY_STEP", "REPORT_STEP", "RULE_STEP") and re.fullmatch(r"\d+", literal):
            default = _seconds(literal)
        elif label == "START_TIME" and re.fullmatch(r"datetime_encodeTime\(0,\s*0,\s*0\)", literal):
            default = "00:00:00"
        elif label == "END_TIME" and literal == "0.0":
            default = "00:00:00"
    elif "sstrncpy(" in body:
        kind = "STRING"
    else:
        raise ValueError(f"[OPTIONS] {word}: cannot read how project_readOption reads it")
    if default is not None and note:
        help_text = f"{help_text} Engine default comment: {note}."
    return _row("OPTIONS", word, kind, choices, help_text, default)


def report_rows(files: dict[str, str], tables: dict[str, list[str]]) -> tuple[list[dict[str, object]], list[str]]:
    """The ``[REPORT]`` rows read by ``report_readOptions`` and the keywords it reads and ignores."""
    words = tables["ReportWords"]
    defaults = _defaults(files["project.c"])
    body = "\n".join(_function(files["report.c"], "int report_readOptions("))
    flags = {int(index): (name, word) for index, name, word in
             re.findall(r"case (\d+):\s+RptFlags\.(\w+) = m;\s+return 0;\s+//\s*(\w+)", body)}
    ignored = [int(index) for index, word in re.findall(r"case (\d+):\s+return 0;\s+//\s*(\w+) deprecated", body)]
    lists = {int(index): name for index, name in re.findall(r"case (\d+):\s+m = \w+;\s+break;\s+//\s*(\w+)", body)}
    rows: list[dict[str, object]] = []
    for index, word in enumerate(words):
        if index in flags:
            variable = f"RptFlags.{flags[index][0]}"
            default = _choice_default(defaults[variable][0], tables["NoYesWords"], {}) if variable in defaults else None
            rows.append(_row("REPORT", word, "STRING", list(tables["NoYesWords"]),
                             f"Report flag {word}; takes {' or '.join(tables['NoYesWords'])}.", default))
        elif index in lists:
            variable = f"RptFlags.{ {'Subcatchments': 'subcatchments', 'Nodes': 'nodes', 'Links': 'links'}[lists[index]] }"
            default = _choice_default(defaults[variable][0], tables["NoneAllWords"], {}) if variable in defaults else None
            rows.append(_row("REPORT", word, "STRING", [],
                             f"Reports {' or '.join(tables['NoneAllWords'])} of the objects, or only the listed IDs.", default))
        elif index not in ignored:
            raise ValueError(f"[REPORT] {word}: report_readOptions holds no case {index}")
    return rows, [f"[REPORT] {words[index]} (read and ignored)" for index in ignored]


def build(files: dict[str, str]) -> dict[str, object]:
    """The solver source files -> the dictionary body: keywords, sections, vocabularies, unexposed."""
    text = strings(files["text.h"])
    tables = word_tables(files["keywords.c"], text)
    options = option_rows(files, tables)
    reported, ignored = report_rows(files, tables)
    rows = options + reported
    for field in ("identifier", "keyword"):
        seen = [(row["rubrique"][0], row[field]) for row in rows]
        if len(set(seen)) != len(seen):
            raise ValueError(f"the source spells a {field} twice")
    return {
        "keywords": rows,
        "sections": {word.removeprefix("[").rstrip("]"): {"match": word} for word in tables["SectWords"]},
        "vocabularies": tables,
        "unexposed": ignored,
    }


def extract(dest: Path, files: dict[str, str] | None = None, ref: str = SWMM_REF) -> dict[str, int]:
    """Write ``swmm.json`` into ``dest`` -> counts.

    The fresh body takes ``module``, ``engine``, ``keywords``, ``sections``, ``vocabularies`` and ``unexposed``;
    every other key the committed file carries (the authored ``inputs``) stays."""
    files = fetch_source(ref) if files is None else files
    body = build(files)
    dest.mkdir(parents=True, exist_ok=True)
    committed = module_input_dir() / "swmm.json"
    doc = json.loads(committed.read_text()) if committed.is_file() else {}
    doc.update({
        "module": "swmm",
        "engine": {"name": "SWMM", "version": ref, "source": _URL.format(ref=ref),
                   "source_sha256": SWMM_ARCHIVE_SHA256,
                   "files": {name: hashlib.sha256(files[name].encode("utf-8")).hexdigest() for name in SOURCE_FILES}},
        **body})
    (dest / "swmm.json").write_text(json.dumps(doc, indent=2) + "\n")
    return {"keywords": len(body["keywords"]), "sections": len(body["sections"]),
            "vocabularies": len(body["vocabularies"]), "unexposed": len(body["unexposed"])}


def main() -> int:
    counts = extract(module_input_dir())
    print(json.dumps(counts, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
