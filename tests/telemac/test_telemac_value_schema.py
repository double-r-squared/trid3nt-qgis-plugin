"""A template's values read their schema off the module input JSON its STEERING drives.

The registered workflow hydrates the engine's declared values at import, so the wire carries
the schema the JSON states.
"""

from __future__ import annotations

import json

from trid3nt.engines.telemac.modules.module import module_input_dir
from seated import template_tool


def _workflow():
    return template_tool("telemac_dye_release").workflow


def test_the_registered_workflow_hydrates_its_values():
    spill = _workflow().input("spill_duration_s")
    assert (spill.default, spill.bounds, spill.units) == (300.0, (1.0, 86400.0), "s")
    assert spill.desc.startswith("Finite pulse injection window")
    assert _workflow().input("release").type.__name__ == "Point"


def test_the_schema_source_is_the_steering_modules_dictionary():
    interface = _workflow().template.INTERFACE
    doc = json.loads((module_input_dir() / "telemac2d.json").read_text())
    section = doc["inputs"][interface.body.MODULE]
    assert {"spill_duration_s", "release", "decaying_substance"} <= set(section)
    assert "telemac_dye_release" not in doc["inputs"]
