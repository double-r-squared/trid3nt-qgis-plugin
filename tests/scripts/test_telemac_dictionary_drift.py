"""The committed TELEMAC dictionaries are the image's dictionaries, not a copy of them.

The dictionary under ``engines/telemac/modules/module_input/`` is generated data, valid only
while it agrees with the engine's own keyword dictionaries, so this re-extracts
in-image and compares. Without the image the check SKIPS - it never passes on
absence."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "extract_telemac_dictionary.py"

#: What the seven exposed dictionaries hold together.
_TOTAL_KEYWORDS = 1444

#: How many of those the engine's own dictionaries give no help text for, all of
#: them KHIONE physical constants.
_UNDESCRIBED = 25


def _extractor():
    """The script, imported by path - ``scripts/`` is not a package."""
    spec = importlib.util.spec_from_file_location("extract_telemac_dictionary", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_exposed_module_has_a_committed_dictionary():
    extractor = _extractor()
    committed = {path.stem: json.loads(path.read_text())
                 for path in extractor.module_input_dir().glob("*.json")}
    assert set(committed) == set(extractor.MODULES)
    assert sum(len(c["keywords"]) for c in committed.values()) == _TOTAL_KEYWORDS
    undescribed = 0
    for module, dictionary in committed.items():
        assert dictionary["module"] == module
        for slot in dictionary["keywords"]:
            assert slot["type"] in ("INTEGER", "REAL", "LOGICAL", "STRING")
            assert slot["keyword"]
            # The help is the DICTIONARY's own, and KHIONE's carries none for a
            # block of its physical constants. Inventing prose for those would
            # be this suite writing the engine's documentation, so what is
            # pinned is how many rows the engine leaves undescribed.
            undescribed += not slot["help"]
            assert slot["identifier"].isidentifier()
            assert len(slot["rubrique"]) == 3
            assert slot["is_file"] == ("file_role" in slot)
    assert undescribed == _UNDESCRIBED


def test_the_help_carries_no_markup_into_the_surface():
    """A slot's desc is what a reader is given, so no LaTeX may survive in it."""
    extractor = _extractor()
    for path in extractor.module_input_dir().glob("*.json"):
        assert "\\" not in path.read_text(), (
            f"{path.name} still carries LaTeX; widen de_latex in the extractor")


def test_the_committed_dictionary_is_what_the_image_says_today(tmp_path):
    extractor = _extractor()
    if not extractor.engine_present():
        pytest.skip(f"the opentelemac tree is not installed: the dictionaries "
                    "are extracted from it (scripts/fetch_opentelemac.sh)")
    extractor.extract_dictionaries(tmp_path)
    for module in extractor.MODULES:
        committed = (extractor.module_input_dir() / f"{module}.json").read_text()
        assert (tmp_path / f"{module}.json").read_text() == committed, (
            f"{module}.json has drifted from the image's dictionary; re-run "
            "scripts/extract_telemac_dictionary.py and read the diff")


def test_mascaret_dictionary_regeneration_matches_the_pinned_commit(tmp_path):
    extractor = _extractor()
    if not extractor.engine_present():
        pytest.skip("the pinned opentelemac tree is not installed")
    assert extractor.extract_dictionaries(tmp_path, ("mascaret",)) == {"mascaret": 365}
    generated = (tmp_path / "mascaret.json").read_bytes()
    committed = extractor.module_input_dir("mascaret") / "mascaret.json"
    assert generated == committed.read_bytes()
    extractor.extract_dictionaries(tmp_path, ("mascaret",))
    assert generated == (tmp_path / "mascaret.json").read_bytes()
