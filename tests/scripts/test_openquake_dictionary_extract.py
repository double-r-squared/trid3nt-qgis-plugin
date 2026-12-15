"""Regenerate the OpenQuake dictionary from the engine's own validation class, read in the pinned image."""

import os
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/extract_openquake_dictionary.py"
DICTIONARY = ROOT / "trid3nt/engines/openquake/modules/module_input/openquake.json"


def _raw(**over):
    raw = {"version": "3.23.5", "known_inputs": ["rupture_model"], "params": [
        {"name": "gsim", "validator": "utf8", "choices": None, "has_default": True, "default": "[FromFile]"},
        {"name": "truncation_level", "validator": "<lambda>", "choices": None, "has_default": False, "default": None},
        {"name": "ses_seed", "validator": "positiveint", "choices": None, "has_default": True, "default": 42},
        {"name": "max_potential_gmfs", "validator": "positiveint", "choices": None, "has_default": True, "default": 1e12},
        {"name": "mean", "validator": "boolean", "choices": None, "has_default": True, "default": True},
        {"name": "reference_vs30_value", "validator": "positivefloat", "choices": None, "has_default": True, "default": float("nan")},
        {"name": "maximum_distance", "validator": "new", "choices": None, "has_default": False, "default": None},
        {"name": "intensity_measure_types", "validator": "intensity_measure_types", "choices": None, "has_default": True, "default": ""},
        {"name": "rupture_dict", "validator": "dictionary", "choices": None, "has_default": True, "default": {}},
        {"name": "calculation_mode", "validator": "Choice('scenario')", "choices": ["scenario"], "has_default": False, "default": None},
        {"name": "base_path", "validator": "utf8", "choices": None, "has_default": True, "default": "."}],
        "help": {"gsim": "Used to specify a GSIM.", "base_path": "INTERNAL", "ses_seed": "The seed."}}
    return {**raw, **over}


def test_extract_types_each_keyword_by_its_validator_and_keeps_the_engines_defaults():
    build = runpy.run_path(str(SCRIPT))["build"]
    rows = {row["identifier"]: row for row in build(_raw())["keywords"]}

    assert "base_path" not in rows and "rupture_model_file" in rows and rows["rupture_model_file"]["is_file"]
    assert (rows["gsim"]["type"], rows["gsim"]["default"], rows["gsim"]["help"]) == ("STRING", "[FromFile]", "Used to specify a GSIM.")
    assert rows["max_potential_gmfs"]["default"] == 10 ** 12 and rows["max_potential_gmfs"]["type"] == "INTEGER"
    assert (rows["mean"]["type"], rows["mean"]["default"]) == ("LOGICAL", True)
    assert (rows["maximum_distance"]["type"], rows["intensity_measure_types"]["type"], rows["rupture_dict"]["type"]) == ("ARRAY", "ARRAY", "STRUCT")
    assert (rows["calculation_mode"]["type"], rows["calculation_mode"]["choices"]) == ("STRING", ["scenario"])
    assert "default" not in rows["truncation_level"] and "default" not in rows["reference_vs30_value"]
    assert not any(row["mandatory"] for row in rows.values())


def test_extract_refuses_an_image_that_is_not_the_pinned_release_and_a_keyword_stated_twice():
    build = runpy.run_path(str(SCRIPT))["build"]
    with pytest.raises(ValueError, match="pinned to 3.23.5"):
        build(_raw(version="3.24.0"))
    twice = _raw(known_inputs=["gsim"], params=[_raw()["params"][0]])
    twice["params"][0] = {**twice["params"][0], "name": "gsim_file"}
    with pytest.raises(ValueError, match="twice"):
        build(twice)


def test_regeneration_matches_committed_dictionary_byte_for_byte(tmp_path):
    image = os.environ.get("TRID3NT_OPENQUAKE_IMAGE")
    if not image:
        pytest.skip("Set TRID3NT_OPENQUAKE_IMAGE to the pinned worker image to regenerate the dictionary from it.")
    extract = runpy.run_path(str(SCRIPT))["extract"]
    dest = tmp_path / "openquake.json"
    extract(dest, image)
    first = dest.read_bytes()
    extract(dest, image)
    assert dest.read_bytes() == first == DICTIONARY.read_bytes()
