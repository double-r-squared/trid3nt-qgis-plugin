"""The EPANET extractor regenerates the keyword rows from the manual and keeps the authored sections beside them.

Offline: the manual is a committed excerpt of the pinned release's own text (its keyword sections and
[JUNCTIONS]); the committed dictionary is a temporary one holding an authored ``inputs`` section."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_EXCERPT = _ROOT / "tests" / "fixtures" / "epanet" / "input_keywords_excerpt.rst"
_COMMITTED = _ROOT / "trid3nt" / "workflows" / "epanet" / "modules" / "module_input" / "epanet.json"


def _extractor():
    """The script, imported by path - ``scripts/`` is not a package."""
    spec = importlib.util.spec_from_file_location(
        "extract_epanet_dictionary", _ROOT / "scripts" / "extract_epanet_dictionary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_regeneration_replaces_the_keywords_and_keeps_the_authored_inputs(monkeypatch, tmp_path):
    extractor = _extractor()
    authored = {"epanet": {"duration": {"desc": "stated by the person", "type": "float"}}}
    (tmp_path / "epanet.json").write_text(json.dumps(
        {"module": "epanet", "keywords": [{"identifier": "STALE"}], "inputs": authored}))
    monkeypatch.setattr(extractor, "module_input_dir", lambda: tmp_path)

    counts = extractor.extract(tmp_path, text=_EXCERPT.read_text(), ref="2.2.0")

    written = json.loads((tmp_path / "epanet.json").read_text())
    assert counts["keywords"] == len(written["keywords"]) == 42
    assert "STALE" not in {row["identifier"] for row in written["keywords"]}
    assert written["inputs"] == authored
    assert written["engine"]["version"] == "2.2.0"


def test_the_committed_keyword_rows_are_what_the_pinned_manual_extracts_to():
    rows, sections, unexposed = _extractor().build(_EXCERPT.read_text())
    committed = json.loads(_COMMITTED.read_text())
    assert rows == committed["keywords"]
    assert sections["JUNCTIONS"] == committed["sections"]["JUNCTIONS"]
    assert unexposed == committed["unexposed"]


def test_the_dictionary_is_pinned_to_the_engine_the_worker_carries():
    dockerfile = (_ROOT / "workers" / "epanet" / "Dockerfile").read_text()
    pinned = re.search(r"^ARG EPANET_VERSION=(\S+)$", dockerfile, re.MULTILINE).group(1)
    committed = json.loads(_COMMITTED.read_text())
    assert committed["engine"]["version"] == pinned == _extractor().EPANET_REF


def test_a_value_cell_the_extractor_cannot_read_refuses_by_row(tmp_path):
    text = (_EXCERPT.read_text().replace("**VISCOSITY**         value", "**VISCOSITY**         a number or so"))
    with pytest.raises(ValueError, match=r"\[OPTIONS\] VISCOSITY: cannot read the value cell"):
        _extractor().build(text)


def test_a_default_is_read_only_where_the_prose_spells_one_literal():
    rows = {row["identifier"]: row for row in _extractor().build(_EXCERPT.read_text())[0]}
    assert rows["OPTIONS_UNITS"]["default"] == "GPM"
    assert rows["OPTIONS_ACCURACY"]["default"] == 0.001
    assert rows["OPTIONS_UNBALANCED"]["default"] == "STOP"
    assert "default" not in rows["TIMES_HYDRAULIC_TIMESTEP"]
    assert "default" not in rows["TIMES_QUALITY_TIMESTEP"]


def test_a_value_with_more_words_than_its_choices_keeps_no_choice_list():
    rows = {row["identifier"]: row for row in _extractor().build(_EXCERPT.read_text())[0]}
    assert rows["OPTIONS_HEADLOSS"]["choices"] == ["H-W", "D-W", "C-M"]
    assert "choices" not in rows["OPTIONS_UNBALANCED"]
    assert "CONTINUE n" in rows["OPTIONS_UNBALANCED"]["help"]


def test_the_energy_table_exposes_the_global_rows_and_leaves_the_per_pump_rows_out():
    rows, _, unexposed = _extractor().build(_EXCERPT.read_text())
    energy = {row["keyword"] for row in rows if row["rubrique"] == ["ENERGY"]}
    assert energy == {"GLOBAL PRICE", "GLOBAL PATTERN", "GLOBAL EFFIC", "DEMAND CHARGE"}
    assert any("PUMP" in row for row in unexposed)
