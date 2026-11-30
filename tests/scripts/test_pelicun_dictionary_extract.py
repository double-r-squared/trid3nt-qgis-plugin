"""Regenerate the Pelicun dictionary from verified release files."""

import json
import os
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/extract_pelicun_dictionary.py"
DICTIONARY = ROOT / "trid3nt/engines/pelicun/modules/module_input/pelicun.json"


def test_extract_preserves_native_configuration_and_loss_ids():
    build = runpy.run_path(str(SCRIPT))["build"]
    defaults = b'{"Options":{"Seed":null,"Verbose":false}}'
    schema = b'{"properties":{"DL":{"properties":{"Demands":{"type":"object"}}}}}'
    losses = (
        b"ID,Incomplete,Demand-Type,Demand-Unit,Demand-Offset,Demand-Directional,DV-Unit,LossFunction-Theta_0\n"
        b'structural.105.RES1.FIA.one_floor.no_basement.a_zone-Cost,0,Peak Inundation Height,ft,0,1,loss_ratio,"0,1|0,1"\n'
    )
    dictionary = build(defaults, schema, losses)
    assert dictionary["assessment_configuration"] == {
        "defaults": json.loads(defaults), "schema": json.loads(schema),
    }
    assert dictionary["flood_loss_functions"] == [
        "structural.105.RES1.FIA.one_floor.no_basement.a_zone-Cost",
    ]


def test_regeneration_matches_committed_dictionary_byte_for_byte(tmp_path):
    wheel_dir = os.environ.get("TRID3NT_PELICUN_WHEELS")
    if not wheel_dir:
        pytest.skip("Set TRID3NT_PELICUN_WHEELS to the pinned release wheels directory.")
    extract = runpy.run_path(str(SCRIPT))["extract"]
    dest = tmp_path / "pelicun.json"
    extract(dest, Path(wheel_dir))
    first = dest.read_bytes()
    extract(dest, Path(wheel_dir))
    assert dest.read_bytes() == first == DICTIONARY.read_bytes()
