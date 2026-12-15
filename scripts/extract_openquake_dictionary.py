#!/usr/bin/env python3
"""Extract the OpenQuake job.ini keyword surface from the engine's own validation class.

The engine states every job.ini keyword as a ``valid.Param`` of ``OqParam`` (its validator and default) and
documents it in the module docstring of ``openquake.commonlib.oqvalidation``. Both are read inside the pinned
worker image, never from memory: the image is the release. A keyword the engine documents as INTERNAL is not
exposed. The input files a job names (``rupture_model_file`` ...) are the engine's ``KNOWN_INPUTS`` spelled with
the ``_file`` suffix.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_DEST = _ROOT / "trid3nt" / "engines" / "openquake" / "modules" / "module_input" / "openquake.json"
_IMAGE = "trid3nt-local/openquake:latest"
_VERSION = "3.23.5"
_FILE = "job.ini"

#: Run inside the image: the engine's own parameters, validators, defaults and documentation as one JSON document.
_SNIPPET = r'''
import json, re
from openquake.baselib import __version__
from openquake.commonlib import oqvalidation
from openquake.commonlib.oqvalidation import OqParam
from openquake.hazardlib import valid

rows = []
for name, p in vars(OqParam).items():
    if not isinstance(p, valid.Param):
        continue
    v = p.validator
    inner = getattr(v, "cast", None) if type(v).__name__ == "NoneOr" else None
    shown = inner if inner is not None else v
    choices = list(shown.choices) if hasattr(shown, "choices") else None
    kind = shown.__name__ if hasattr(shown, "__name__") else type(shown).__name__
    d = p.default
    has_default = type(d).__name__ != "object"
    try:
        json.dumps(d)
        default = d
    except (TypeError, ValueError):
        default = repr(d)
    rows.append({"name": name, "validator": kind, "choices": choices,
                 "has_default": has_default, "default": default if has_default else None})
helps, current = {}, None
for line in oqvalidation.__doc__.splitlines():
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*$", line)
    if m:
        current = m.group(1)
        helps[current] = []
    elif current is not None:
        helps[current].append(line)
helps = {k: " ".join(x.strip() for x in v if x.strip()) for k, v in helps.items()}
print(json.dumps({"version": __version__, "known_inputs": sorted(OqParam.KNOWN_INPUTS), "params": rows, "help": helps}))
'''

_BOOL = {"boolean"}
_INT = {"int", "positiveint", "compose(nonzero,positiveint)"}
_REAL = {"positivefloat", "<lambda>"}
_LIST = {"namelist", "namelists", "positiveints", "positivefloats", "probabilities", "intensity_measure_types"}
_STRUCT = {"dictionary", "dict", "floatdict", "intensity_measure_types_and_levels", "disagg_outputs"}
#: A value the engine reads as a number or as a dictionary by trt (``IntegrationDistance.new``).
_EITHER = {"new"}


def read_engine(image: str = _IMAGE) -> dict[str, Any]:
    """The engine's parameter table as the image states it; the container has no network."""
    said = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python", image, "-c", _SNIPPET],
        check=True, capture_output=True, text=True).stdout
    return json.loads(said)


def _type_of(validator: str, choices: list[str] | None) -> str:
    if choices:
        return "STRING"
    if validator in _BOOL:
        return "LOGICAL"
    if validator in _INT:
        return "INTEGER"
    if validator in _REAL:
        return "REAL"
    if validator in _LIST or validator in _EITHER:
        return "ARRAY"
    if validator in _STRUCT:
        return "STRUCT"
    return "STRING"


def _default_of(row: dict[str, Any], kind: str) -> tuple[bool, Any]:
    """The engine's default as a JSON value, or none: an unset one, a NaN and a sentinel object state nothing."""
    if not row["has_default"]:
        return False, None
    value = row["default"]
    if value is None or (isinstance(value, float) and not math.isfinite(value)) or isinstance(value, str) and value.startswith("<"):
        return False, None
    if kind == "INTEGER" and isinstance(value, float):
        value = int(value)
    if kind == "STRUCT" and isinstance(value, (dict, list)) and any(
            isinstance(item, float) and not math.isfinite(item) for item in (value.values() if isinstance(value, dict) else value)):
        return False, None
    return True, value


def build(raw: dict[str, Any]) -> dict[str, Any]:
    """The engine's parameter table -> the dictionary: one row per exposed keyword, in the engine's order."""
    helps = raw["help"]
    keywords: list[dict[str, Any]] = []
    for row in raw["params"]:
        name = row["name"]
        said = helps.get(name, "")
        if said == "INTERNAL":
            continue
        kind = _type_of(row["validator"], row["choices"])
        entry: dict[str, Any] = {
            "keyword": name, "identifier": name, "type": kind, "shape": "", "size": 1, "unbounded": False,
            "help": said, "rubrique": [_FILE], "is_file": False, "mandatory": False}
        has, value = _default_of(row, kind)
        if has:
            entry["default"] = value
        if row["choices"]:
            entry["choices"] = [str(choice) for choice in row["choices"]]
        keywords.append(entry)
    for name in raw["known_inputs"]:
        keywords.append({
            "keyword": f"{name}_file", "identifier": f"{name}_file", "type": "STRING", "shape": "", "size": 1,
            "unbounded": False, "help": f"The {name} input of the job: a file in the run directory, named as the job.ini states it.",
            "rubrique": [_FILE], "is_file": True, "mandatory": False})
    names = [entry["identifier"] for entry in keywords]
    if len(set(names)) != len(names):
        raise ValueError("the engine states one keyword twice.")
    if raw["version"] != _VERSION:
        raise ValueError(f"the image runs OpenQuake {raw['version']}, the dictionary is pinned to {_VERSION}.")
    return {"module": "openquake", "engine": {"name": "OpenQuake engine", "version": raw["version"],
                                              "source": "openquake.commonlib.oqvalidation.OqParam"},
            "keywords": keywords}


def extract(dest: Path, image: str = _IMAGE) -> None:
    """Write the dictionary to the named file from the pinned image."""
    dest.write_bytes((json.dumps(build(read_engine(image)), indent=2) + "\n").encode("utf-8"))


def main() -> None:
    """Regenerate the checked-in dictionary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default=_IMAGE)
    extract(_DEST, parser.parse_args().image)


if __name__ == "__main__":
    main()
