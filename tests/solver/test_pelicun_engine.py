"""Pelicun dispatch and isolated verification of the pinned Hazus flood curves."""

import csv
import hashlib
import io
import json
import os
import runpy
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CURVES = {
    "structural": "structural.105.RES1.FIA.one_floor.no_basement.a_zone",
    "contents": "contents.021.RES1.FIA.one_floor.no_basement.a_zone",
}


def test_pelicun_dispatch_registers_by_name(tmp_path):
    from trid3nt.solver.code_provenance import engine_paths
    from trid3nt.solver.solver import LOCAL_SOLVER_SPEC_REGISTRY, _with_declared_network, load_engine

    load_engine("pelicun")
    spec = LOCAL_SOLVER_SPEC_REGISTRY["pelicun"]()
    argv = _with_declared_network(spec, spec.build_argv("run1", tmp_path, []))
    assert argv[:7] == ["docker", "run", "--network", "none", "--rm", "--name", "run1"]
    assert engine_paths("pelicun") == ("workers/pelicun/", "trid3nt/engines/pelicun/")
    assert spec.classify_exit(tmp_path, 0)[0] == "error"


def test_isolated_image_verification_against_pinned_dlml_tables(tmp_path):
    wheel_dir = os.environ.get("TRID3NT_PELICUN_WHEELS")
    if not wheel_dir or not os.environ.get("TRID3NT_PELICUN_SMOKE"):
        pytest.skip("Set TRID3NT_PELICUN_WHEELS and TRID3NT_PELICUN_SMOKE for the image gate.")
    print("ISOLATED VERIFICATION - SYNTHETIC BUILDING AND DEPTHS - NO PHYSICS VALIDATION")
    from trid3nt.engines.pelicun.engine import classify_exit

    extract = runpy.run_path(str(ROOT / "scripts/extract_pelicun_dictionary.py"))
    _, _, table = extract["release_files"](Path(wheel_dir))
    source = {row["ID"]: row for row in csv.DictReader(io.StringIO(table.decode()))}
    relative_depths = (0, 1, 1.5, 2, 4)
    floor = 2
    (tmp_path / "manifest.json").write_text(json.dumps({
        "case": {"module": "pelicun", "asset": "asset.json", "demand": "demand.csv"},
        "outputs": ["pelicun_losses.csv", "pelicun_metrics.json", "pelicun.log"],
    }))
    asset = tmp_path / "asset.json"
    asset.write_text(json.dumps({"first_floor_height_ft": floor, **CURVES}))
    with (tmp_path / "demand.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerows([("", "PIH-0-1"), ("Units", "ft")])
        writer.writerows((i, floor + depth) for i, depth in enumerate(relative_depths))

    image = os.environ["TRID3NT_PELICUN_SMOKE"]
    built_source = subprocess.check_output([
        "docker", "run", "--rm", "--network", "none", "--entrypoint", "cat",
        image, "/worker/entrypoint.py",
    ])
    assert hashlib.sha256(built_source).digest() == hashlib.sha256(
        (ROOT / "workers/pelicun/entrypoint.py").read_bytes()
    ).digest()
    command = [
        "docker", "run", "--rm", "--network", "none", "-v", f"{tmp_path}:/data",
        "-w", "/data", image,
    ]
    code = subprocess.run(command, check=False).returncode
    status, _, error, metrics = classify_exit(tmp_path, code)
    assert status == "ok", (error, metrics)
    assert "Loss calculation successful." in (tmp_path / "pelicun.log").read_text()
    assert (metrics["engine_version"], metrics["dlml_version"]) == ("3.10.0", "3.2")
    assert (metrics["realizations"], metrics["component_groups"], metrics["warning_count"]) == (5, 2, 0)
    with (tmp_path / "pelicun_losses.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(relative_depths) + 1
    for curve in CURVES.values():
        ordinates, abscissae = source[f"{curve}-Cost"]["LossFunction-Theta_0"].split("|")
        points = dict(zip(map(float, abscissae.split(",")), map(float, ordinates.split(",")), strict=True))
        column, = [key for key in rows[0] if key.startswith(f"Cost-{curve}-")]
        assert rows[0][column] == "loss_ratio"
        expected = [points[depth] if depth in points else (points[1] + points[2]) / 2
                    for depth in relative_depths]
        assert [float(row[column]) for row in rows[1:]] == pytest.approx(expected, rel=0, abs=1e-12)

    asset.write_text(json.dumps(CURVES))
    code = subprocess.run(command, check=False).returncode
    status, _, error, metrics = classify_exit(tmp_path, code)
    assert code != 0 and status == "error", metrics
    assert metrics["error_code"] == "PELICUN_FIRST_FLOOR_HEIGHT_UNSTATED"
    assert error == "State asset.first_floor_height_ft."
    assert not (tmp_path / "pelicun_losses.csv").exists()
    print("Pelicun image PASS - 5 realizations, structural and contents parity, missing height refused")
