"""The SWMM extractor regenerates the keyword rows from the pinned solver source and keeps the authored sections beside them.

Offline: the source is the committed copy of the pinned release's own solver files; the committed dictionary
is a temporary one holding an authored ``inputs`` section."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "tests" / "fixtures" / "swmm"
_COMMITTED = _ROOT / "trid3nt" / "workflows" / "swmm" / "modules" / "module_input" / "swmm.json"


def _extractor():
    """The script, imported by path - ``scripts/`` is not a package."""
    spec = importlib.util.spec_from_file_location(
        "extract_swmm_dictionary", _ROOT / "scripts" / "extract_swmm_dictionary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _files(extractor):
    return {name: (_FIXTURES / name).read_text() for name in extractor.SOURCE_FILES}


def _rows():
    extractor = _extractor()
    return {row["identifier"]: row for row in extractor.build(_files(extractor))["keywords"]}


def test_a_regeneration_replaces_the_body_and_keeps_the_authored_inputs(monkeypatch, tmp_path):
    extractor = _extractor()
    authored = {"swmm": {"duration": {"desc": "stated by the person", "type": "float"}}}
    (tmp_path / "swmm.json").write_text(json.dumps(
        {"module": "swmm", "keywords": [{"identifier": "STALE"}], "inputs": authored}))
    monkeypatch.setattr(extractor, "module_input_dir", lambda: tmp_path)

    counts = extractor.extract(tmp_path, files=_files(extractor), ref="5.2.4")

    written = json.loads((tmp_path / "swmm.json").read_text())
    assert counts["keywords"] == len(written["keywords"]) == 52
    assert "STALE" not in {row["identifier"] for row in written["keywords"]}
    assert written["inputs"] == authored
    assert written["engine"]["version"] == "5.2.4"


def test_a_second_run_reproduces_the_committed_dictionary_byte_for_byte(tmp_path):
    extractor = _extractor()
    extractor.extract(tmp_path, files=_files(extractor))
    assert (tmp_path / "swmm.json").read_bytes() == _COMMITTED.read_bytes()


def test_the_committed_sources_are_the_ones_the_dictionary_records():
    committed = json.loads(_COMMITTED.read_text())
    for name, digest in committed["engine"]["files"].items():
        assert hashlib.sha256((_FIXTURES / name).read_bytes()).hexdigest() == digest


def test_the_dictionary_is_pinned_to_the_engine_the_worker_carries():
    dockerfile = (_ROOT / "workers" / "swmm" / "Dockerfile").read_text()
    version = re.search(r"^ARG SWMM_VERSION=(\S+)$", dockerfile, re.MULTILINE).group(1)
    sha = re.search(r"^ARG SWMM_SHA256=(\S+)$", dockerfile, re.MULTILINE).group(1)
    extractor = _extractor()
    assert json.loads(_COMMITTED.read_text())["engine"]["version"] == version == extractor.SWMM_REF
    assert sha == extractor.SWMM_ARCHIVE_SHA256


def test_every_option_and_section_the_engine_reads_has_a_row():
    extractor = _extractor()
    files = _files(extractor)
    tables = extractor.word_tables(files["keywords.c"], extractor.strings(files["text.h"]))
    committed = json.loads(_COMMITTED.read_text())
    options = [row["keyword"] for row in committed["keywords"] if row["rubrique"] == ["OPTIONS"]]
    assert options == tables["OptionWords"]
    assert len(committed["sections"]) == len(tables["SectWords"]) == 57
    assert committed["vocabularies"]["FlowUnitWords"] == ["CFS", "GPM", "MGD", "CMS", "LPS", "MLD"]


def test_a_default_is_the_engines_own_setting_in_the_options_own_terms():
    rows = _rows()
    assert rows["OPTIONS_FLOW_UNITS"]["default"] == "CFS"
    assert rows["OPTIONS_FLOW_ROUTING"]["default"] == "DYNWAVE"
    assert rows["OPTIONS_ROUTING_STEP"]["default"] == 20.0
    assert rows["OPTIONS_WET_STEP"]["default"] == "00:05:00"
    assert rows["OPTIONS_SYS_FLOW_TOL"]["default"] == 5.0
    assert rows["OPTIONS_THREADS"]["default"] == 1
    assert rows["REPORT_CONTINUITY"]["default"] == "YES"


def test_an_unstated_default_is_no_default():
    rows = _rows()
    for identifier in ("OPTIONS_START_DATE", "OPTIONS_END_DATE", "OPTIONS_REPORT_START_DATE",
                       "OPTIONS_SWEEP_START", "OPTIONS_TEMPDIR"):
        assert "default" not in rows[identifier]


def test_the_flow_routing_choices_hold_the_older_spellings_the_engine_still_reads():
    assert {"DYNWAVE", "DW", "KINWAVE", "KW", "NONE"} <= set(_rows()["OPTIONS_FLOW_ROUTING"]["choices"])


def test_an_option_the_reader_does_not_place_refuses_by_name():
    extractor = _extractor()
    files = _files(extractor)
    files["project.c"] = files["project.c"].replace("case TEMPDIR: // Temporary Directory\n        sstrncpy(TempDir, s2, MAXFNAME);",
                                                    "case TEMPDIR: // Temporary Directory\n        break;")
    with pytest.raises(ValueError, match=r"\[OPTIONS\] TEMPDIR: cannot read how project_readOption reads it"):
        extractor.build(files)
