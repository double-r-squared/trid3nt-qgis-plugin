"""``describe_keywords``: the READ over any carried module's keyword dictionary.

Engine-neutral: a module is whatever dictionary the system carries, named by its
file. Nothing here decides anything and nothing here runs. What a caller does
with a keyword it learns is state it on a fill, through the
``keywords={NAME: value}`` floor every template's wire carries."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.inputs.user_input import nearest
from trid3nt.tools import register_tool
from trid3nt.settings import dictionary as settings_dictionary
from trid3nt.settings import input_dir as settings_input_dir
from trid3nt.workflows.epanet.modules.module import (
    module_input_dir as epanet_input_dir)
from trid3nt.workflows.geoclaw.modules.module import (
    module_input_dir as geoclaw_input_dir)
from trid3nt.workflows.modflow.modules.module import (
    module_input_dir as modflow_input_dir)
from trid3nt.workflows.pestpp.modules.module import (
    module_input_dir as pestpp_input_dir)
from trid3nt.workflows.runtime.module import load_module_input
from trid3nt.workflows.telemac.modules.module import (
    module_input_dir)

__all__ = ["DescribeKeywordsError", "describe_keywords"]

#: Words that name no keyword. A query is a person's sentence, and matching on
#: its glue would rank every keyword whose help says "the" first.
_GLUE = frozenset((
    "a", "an", "and", "are", "at", "be", "by", "can", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "its", "many", "much", "my", "of", "on", "or",
    "set", "that", "the", "then", "there", "this", "to", "want", "what", "when",
    "where", "which", "with", "you",
))
#: How much a hit in each field is worth. The keyword's own NAME is what a person
#: is usually reaching for; the rubrique is the section it lives in; the help is
#: the widest net and the weakest signal.
_WEIGHTS: Mapping[str, int] = {"keyword": 6, "mnemo": 4, "rubrique": 3, "help": 1}


class DescribeKeywordsError(RuntimeError):
    """The dictionary cannot answer: ``UNKNOWN_MODULE`` or ``UNKNOWN_KEYWORD``."""

    error_code: str
    retryable: bool = False

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


def _carried() -> dict[str, Path]:
    """Every dictionary the system carries, by module name: wherever its wrapper loads its slots from."""
    return {path.stem: directory
            for directory in (module_input_dir(), modflow_input_dir(),
                              geoclaw_input_dir(), pestpp_input_dir(), epanet_input_dir(),
                              settings_input_dir())
            for path in directory.glob("*.json")}


def _calibration_columns(directory: Path, module: str) -> tuple[dict[str, Any], ...]:
    """The list columns the MODFLOW dictionary declares for ``module``: calibration targets, never settable keywords."""
    import json

    path = directory / "columns" / f"{module}.json"
    if not path.is_file():
        return ()
    return tuple({**row, "settable": False, "calibration_target": True}
                 for row in json.loads(path.read_text())["columns"])


def _column_matches(rows: Sequence[Mapping[str, Any]], query: str, limit: int) -> list[dict[str, Any]]:
    """The list columns one question reaches, by their package, name and help."""
    phrase = " ".join(_words(query))
    wanted = {w for w in _words(query) if w not in _GLUE}
    weights = {"keyword": 6, "package": 3, "help": 1}
    scored = []
    for index, row in enumerate(rows):
        text = {"keyword": row["keyword"], "help": row["help"], "package": row["package"]}
        score = sum(weights[field] * len(wanted & set(_words(value))) for field, value in text.items())
        if phrase and phrase in f"{row['package']}_{row['keyword']}".lower():
            score += 24
        if score:
            scored.append((score, index, row))
    return [dict(row) for _score_value, _index, row in sorted(scored, key=lambda item: (-item[0], item[1]))[:limit]]


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", str(text).lower()) if w]


def _score(slot: Any, wanted: set[str], phrase: str) -> int:
    """How well one slot answers the query. Deterministic, and model-free.

    A whole-phrase hit in the name outranks any accumulation of single words."""
    fields = {"keyword": slot.keyword, "mnemo": slot.mnemo,
              "rubrique": " ".join(slot.rubrique), "help": slot.desc}
    score = 0
    for field, text in fields.items():
        hits = wanted & set(_words(text))
        score += _WEIGHTS[field] * len(hits)
    if phrase and phrase in slot.keyword.lower():
        score += 24
    return score


def _row(slot: Any) -> dict[str, Any]:
    """One matched keyword, as the dictionary describes it."""
    row: dict[str, Any] = {
        "keyword": slot.keyword, "type": slot.type, "help": slot.desc,
        "level": slot.level, "is_file": slot.is_file,
        "rubrique": list(slot.rubrique),
    }
    if slot.unit:
        row["unit"] = slot.unit
    if slot.bounds:
        # One pair bounds the whole value; a list is one per element in the keyword's own order.
        row["bounds"] = (list(slot.bounds[0]) if len(slot.bounds) == 1
                         else [list(pair) for pair in slot.bounds])
    if slot.choices:
        row["choices"] = slot.choices
    if slot.source:
        row["source"] = slot.source
    if slot.is_list:
        row["values"] = "a list of any length" if slot.unbounded else slot.size
    if slot.is_open:
        # An emptiness a reader has to be able to see: the dictionary answers
        # this keyword with nothing at all, so what the engine does with it
        # unset is the engine's own business, not a value this states.
        row["engine_default"] = None
        row["open"] = True
        row["required"] = slot.is_required
    else:
        row["engine_default"] = slot.engine_default
    return row


@register_tool(
    AtomicToolMetadata(
        name="describe_keywords",
        ttl_class="live-no-cache",
    ),
    read_only_hint=True,
    open_world_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
)
def describe_keywords(module: str = "", keyword: str | list[str] = "",
                      query: str | list[str] = "", limit: int = 12,
                      template: str = "") -> dict[str, Any]:
    """Read a simulation module's own keyword DICTIONARY: keywords' entries, or the keywords questions reach - several in ONE call.

    For what a template's inputs do not name - a friction law, a turbulence
    model, an ice process, a wave spectrum - in ANY carried module (telemac2d,
    telemac3d, khione, tomawac, gaia, artemis, waqtel, gwf, gwt, gwe, prt, geoclaw,
    pestpp, settings, ...). State what you learn on the call: `keywords={"LAW OF BOTTOM FRICTION": 4}`;
    on a run of several bodies the name carries its body first, as
    `keywords={"gwt: IMS_PRINT_OPTION": "ALL"}`. Never runs anything; never
    picks a template.

    Args:
        module: The dictionary to read; EMPTY lists the carried modules.
        keyword: One keyword's exact name or identifier, or a LIST of them -> each entry; an
            unknown one is refused with the nearest spellings.
        query: Words ("bottom friction", "frazil ice") matched against names, sections and
            help, or a LIST of such questions answered each apart; with no keyword or query,
            the section index.
        limit: How many matches per question, at most 50.
        template: A registered template or bare entry. Lists its inputs with their full
            descriptions, or returns the inputs named by keyword.

    Returns ``{module, entry}`` for one keyword, ``{module, entries, unknown}`` for a list,
    ``{module, matches}`` for one question and ``{module, answers}`` for a list, the matches
    grouped by rubrique, best first.
    """
    if template:
        return _template_inputs(template, keyword)
    carried = _carried()
    name = str(module or "").strip().lower()
    if not name:
        return {"modules": [
            {"module": m,
             "keyword_count": len(load_module_input(
                 m, directory=carried[m]))}
            for m in sorted(carried)]}
    if name not in carried:
        raise DescribeKeywordsError(
            "UNKNOWN_MODULE",
            f"there is no keyword dictionary for {module!r} ({nearest(name, sorted(carried))}); "
            f"the carried modules are {', '.join(sorted(carried))}.")
    dictionary = (settings_dictionary() if name == "settings"
                  else load_module_input(name, directory=carried[name]))
    columns = _calibration_columns(carried[name], name)
    if isinstance(keyword, (list, tuple)):
        entries, unknown = [], []
        for asked in keyword:
            try:
                entries.append(_entry(name, dictionary, str(asked)))
            except DescribeKeywordsError as exc:
                column = _column_entry(columns, str(asked))
                if column is None:
                    unknown.append(str(exc))
                else:
                    entries.append(column)
        if not entries:
            raise DescribeKeywordsError("UNKNOWN_KEYWORD", " ".join(unknown))
        return {"module": name, "keyword_count": len(dictionary), "entries": entries,
                **({"unknown": unknown} if unknown else {})}
    asked = str(keyword or "").strip()
    if asked:
        try:
            return {"module": name, "keyword_count": len(dictionary),
                    "entry": _entry(name, dictionary, asked)}
        except DescribeKeywordsError:
            column = _column_entry(columns, asked)
            if column is None:
                raise
            return {"module": name, "keyword_count": len(dictionary), "entry": column}
    if isinstance(query, (list, tuple)):
        return {"module": name, "keyword_count": len(dictionary),
                "answers": [{"query": str(q), **_matches(dictionary, str(q), limit),
                             **({"calibration_columns": _column_matches(columns, str(q), limit)}
                                if columns else {})}
                            for q in query]}
    if not str(query or "").strip():
        sections: dict[str, int] = {}
        for slot in dictionary.values():
            head = slot.rubrique[0] if slot.rubrique else ""
            sections[head] = sections.get(head, 0) + 1
        return {"module": name, "keyword_count": len(dictionary),
                "sections": [{"rubrique": head, "keywords": count}
                             for head, count in sorted(sections.items())],
                "modules": sorted(carried),
                **({"calibration_columns": len(columns)} if columns else {})}
    return {"module": name, "query": str(query), "keyword_count": len(dictionary),
            **_matches(dictionary, str(query), limit),
            **({"calibration_columns": _column_matches(columns, str(query), limit)} if columns else {})}


def _column_entry(rows: Sequence[Mapping[str, Any]], asked: str) -> dict[str, Any] | None:
    """One list column by ``PACKAGE_COLUMN`` or a unique column name -> its read-only calibration row."""
    wanted = asked.strip().upper()
    by_package = [row for row in rows if f"{row['package']}_{row['keyword']}" == wanted]
    if len(by_package) == 1:
        return _column_row(by_package[0])
    by_name = [row for row in rows if row["keyword"] == wanted]
    return _column_row(by_name[0]) if len(by_name) == 1 else None


def _column_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """A list column as describe_keywords states it: a calibration target, never a settable keyword."""
    return {"keyword": f"{row['package']}_{row['keyword']}", "type": row["type"], "help": row["help"],
            "rubrique": ["calibration targets"], "package": row["package"], "column": row["keyword"],
            "recarray": row["recarray"], "settable": False, "calibration_target": True}


def _template_inputs(template: str, keyword: str | list[str]) -> dict[str, Any]:
    from trid3nt.tools import TOOL_REGISTRY

    entry = TOOL_REGISTRY.get(template.strip().lower())
    workflow = getattr(getattr(entry, "fn", None), "workflow", None)
    if workflow is None:
        raise DescribeKeywordsError("UNKNOWN_TEMPLATE", "No registered entry has that name.")
    rows = {row.name: {"name": row.name, "help": row.doc_line}
            for row in workflow.inputs if row.fills_from_user}
    if not keyword:
        return {"template": workflow.name, "inputs": list(rows.values())}
    names = [keyword] if isinstance(keyword, str) else keyword
    entries = [rows[name.strip().lower()] for name in names if name.strip().lower() in rows]
    unknown = [name for name in names if name.strip().lower() not in rows]
    if not entries:
        raise DescribeKeywordsError("UNKNOWN_INPUT", f"No named input matches on {workflow.name}.")
    if isinstance(keyword, str):
        return {"template": workflow.name, "entry": entries[0]}
    return {"template": workflow.name, "entries": entries,
            **({"unknown": unknown} if unknown else {})}


def _entry(name: str, dictionary: Mapping[str, Any], asked: str) -> dict[str, Any]:
    """One keyword's row, by its exact name or identifier; an unknown one refuses with the nearest."""
    by_spelling = {spelling.strip().upper(): slot for ident, slot in dictionary.items()
                   for spelling in (slot.keyword, ident)}
    slot = by_spelling.get(asked.strip().upper())
    if slot is None:
        raise DescribeKeywordsError(
            "UNKNOWN_KEYWORD",
            f"{name} has no keyword {asked!r} "
            f"({nearest(asked.upper(), [s.keyword.upper() for s in dictionary.values()])}).")
    return _row(slot)


def _matches(dictionary: Mapping[str, Any], query: str, limit: int) -> dict[str, Any]:
    """The keywords one question reaches, best first, grouped by rubrique."""
    phrase = " ".join(_words(query))
    wanted = {w for w in _words(query) if w not in _GLUE}
    scored = [(_score(slot, wanted, phrase), index, slot)
              for index, slot in enumerate(dictionary.values())]
    # The dictionary's own order breaks a tie, so the same question asked twice
    # is answered the same way.
    best = sorted((row for row in scored if row[0] > 0),
                  key=lambda row: (-row[0], row[1]))
    kept = best[:max(1, min(int(limit or 12), 50))]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for _score_value, _index, slot in kept:
        head = slot.rubrique[0] if slot.rubrique else ""
        grouped.setdefault(head, []).append(_row(slot))
    return {"match_count": len(best),
            "matches": [{"rubrique": head, "keywords": rows}
                        for head, rows in grouped.items()]}
