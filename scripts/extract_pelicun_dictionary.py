#!/usr/bin/env python3
"""Extract Pelicun configuration and Hazus flood loss IDs from release wheels.

The native JSON schema and explicit defaults stay intact. The DLML table
provides the loss IDs. Wheel hashes pin the three upstream members.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

_ROOT = Path(__file__).resolve().parents[1]
_DEST = _ROOT / "trid3nt" / "engines" / "pelicun" / "modules" / "module_input" / "pelicun.json"
_PELICUN = ("pelicun-3.10.0-py3-none-any.whl", "d2e56b845afa6b0a4b14ad7ca6cf686bc151c2a7ac7ed887fd78edaec25f0b8f")
_DLML = ("simcenter_dlml-3.2-py3-none-any.whl", "bf145c05a82f3cc81f4ed741160b8bc8907e018b8f42f0efbcac609ac771d8e6")
_DEFAULTS = "pelicun/settings/default_config.json"
_SCHEMA = "pelicun/settings/input_schema.json"
_FLOOD = "dlml/data/flood/building/portfolio/Hazus v6.1/loss_repair.csv"


def _members(wheels: Path, pin: tuple[str, str], *members: str) -> tuple[bytes, ...]:
    filename, digest = pin
    payload = (wheels / filename).read_bytes()
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {filename}")
    with ZipFile(io.BytesIO(payload)) as archive:
        return tuple(archive.read(name) for name in members)


def release_files(wheels: Path) -> tuple[bytes, bytes, bytes]:
    """Read the three dictionary inputs from the verified wheels."""
    defaults, schema = _members(wheels, _PELICUN, _DEFAULTS, _SCHEMA)
    (table,) = _members(wheels, _DLML, _FLOOD)
    return defaults, schema, table


def build(defaults: bytes, schema: bytes, flood_csv: bytes) -> dict:
    """Preserve the explicit native settings and extract the loss identifiers."""
    ids = [row["ID"] for row in csv.DictReader(io.StringIO(flood_csv.decode("utf-8")))]
    if not ids or not all(ids) or len(set(ids)) != len(ids):
        raise ValueError("Hazus flood loss IDs must be present and unique.")
    return {
        "module": "pelicun",
        "engine": {"name": "Pelicun", "version": "3.10.0", "wheel_sha256": _PELICUN[1]},
        "dlml": {"version": "3.2", "wheel_sha256": _DLML[1], "loss_table": _FLOOD},
        "assessment_configuration": {"defaults": json.loads(defaults), "schema": json.loads(schema)},
        "flood_loss_functions": ids,
    }


def extract(dest: Path, wheels: Path) -> None:
    """Write the dictionary to the named file from local, pinned release wheels."""
    payload = json.dumps(build(*release_files(wheels)), indent=2) + "\n"
    dest.write_bytes(payload.encode("utf-8"))


def main() -> None:
    """Regenerate the checked-in dictionary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheels", required=True, type=Path)
    args = parser.parse_args()
    extract(_DEST, args.wheels)


if __name__ == "__main__":
    main()
