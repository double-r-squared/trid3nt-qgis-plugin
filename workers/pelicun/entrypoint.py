"""Run one staged Pelicun flood assessment and save the native loss sample.

The run directory holds the manifest, asset and demand files. The image
provides the Hazus curves and has no network or object-store client.
"""

from __future__ import annotations

import csv
import json
import math
import signal
import time
from importlib.metadata import version
from pathlib import Path

_DATASET = "flood/building/portfolio/Hazus v6.1"
_METRICS = "pelicun_metrics.json"
_LOSSES = "pelicun_losses.csv"
_PENDING_LOSSES = ".pelicun_losses.csv"
_REPORT = "pelicun.log"
_WARNINGS = "pelicun_warnings.log"
_COMPLETION = "Loss calculation successful."
_CURVES = ("structural", "contents")
_HEIGHT = "first_floor_height_ft"
_DEMAND = "PIH-0-1"


class CaseError(ValueError):
    """An invalid staged assessment with a controlled error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Stopped(BaseException):
    """The container's stop arrived. A BaseException, so no ``except Exception`` inside the assessment library absorbs it."""


def _on_stop(_signo: int, _frame: object) -> None:
    raise Stopped


def _json_object(path: Path, code: str, message: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CaseError(code, message) from exc
    if not isinstance(data, dict):
        raise CaseError(code, message)
    return data


def _staged_path(directory: Path, case: dict, field: str, suffix: str) -> Path:
    name = case.get(field)
    if isinstance(name, str) and Path(name).name == name and name.endswith(suffix):
        candidate = directory / name
        if candidate.is_file() and not candidate.is_symlink() and name not in {_METRICS, _LOSSES, _PENDING_LOSSES}:
            return candidate
    raise CaseError("PELICUN_INPUT_UNSTAGED", f"Stage the file named by case.{field}.")


def _asset(path: Path) -> tuple[float, list[str]]:
    asset = _json_object(path, "PELICUN_ASSET_INVALID", "Provide a Pelicun asset object.")
    if asset.keys() - {_HEIGHT, *_CURVES}:
        raise CaseError("PELICUN_ASSET_UNKNOWN_FIELD", "Use only the declared asset fields.")
    height = asset.get(_HEIGHT)
    if height is None:
        raise CaseError("PELICUN_FIRST_FLOOR_HEIGHT_UNSTATED", "State asset.first_floor_height_ft.")
    if type(height) not in (float, int) or not math.isfinite(height):
        raise CaseError("PELICUN_FIRST_FLOOR_HEIGHT_INVALID", "State a finite asset.first_floor_height_ft.")
    curves = []
    for category in _CURVES:
        name = asset.get(category)
        if not isinstance(name, str) or not name.startswith(f"{category}."):
            raise CaseError("PELICUN_CURVE_INVALID", f"State a Hazus flood curve in asset.{category}.")
        curves.append(name)
    return float(height), curves


def _relative_depths(path: Path, height: float) -> list[float]:
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            header = next(rows, [])
            if len(header) != 2 or header[1] != _DEMAND or next(rows, None) != ["Units", "ft"]:
                raise CaseError("PELICUN_DEMAND_UNITS_OR_COLUMN_INVALID", "State PIH-0-1 with Units ft.")
            depths = [float(value) - height for _, value in rows]
    except CaseError:
        raise
    except (OSError, ValueError, csv.Error) as exc:
        raise CaseError("PELICUN_DEMAND_INVALID", "Provide finite PIH-0-1 demand rows.") from exc
    if not depths or not all(map(math.isfinite, depths)):
        raise CaseError("PELICUN_DEMAND_INVALID", "Provide finite PIH-0-1 demand rows.")
    return depths


def _assess(directory: Path, depths: list[float], curves: list[str]) -> dict:
    import pandas as pd
    from dlml import get_file
    from pelicun.assessment import Assessment

    table = pd.read_csv(get_file(_DATASET, "loss_repair.csv"), index_col="ID")
    for category, curve in zip(_CURVES, curves, strict=True):
        row_id = f"{curve}-Cost"
        if row_id not in table.index or table.at[row_id, "Incomplete"] != 0:
            raise CaseError("PELICUN_CURVE_UNAVAILABLE", f"Select a complete DLML curve in asset.{category}.")

    assessment = Assessment({"LogFile": str(directory / _REPORT)})
    demand = pd.DataFrame({_DEMAND: ["ft", *depths]}, index=["Units", *range(len(depths))])
    marginals = pd.DataFrame(
        {"Units": "ea", "Location": 0, "Direction": 1, "Theta_0": 1, "Blocks": 1},
        index=curves,
    )
    assessment.demand.load_sample(demand)
    assessment.asset.load_cmp_model({"marginals": marginals})
    assessment.asset.generate_cmp_sample()
    assessment.loss.decision_variables = ("Cost",)
    assessment.loss.add_loss_map(loss_map_policy="fill")
    assessment.loss.load_model_parameters([table.loc[[f"{curve}-Cost" for curve in curves]]])
    assessment.loss.calculate()

    sample = assessment.loss.sample
    if sample is None or sample.shape != (len(depths), len(curves)) or sample.isna().any().any():
        raise CaseError("PELICUN_LOSS_SAMPLE_INCOMPLETE", "Pelicun did not produce both loss ratios for each realization.")
    report = (directory / _REPORT).read_text(encoding="utf-8")
    if _COMPLETION not in report:
        raise CaseError("PELICUN_NO_COMPLETION", "Pelicun did not report successful loss calculation.")
    pending = directory / _PENDING_LOSSES
    assessment.loss.save_sample(str(pending))
    pending.replace(directory / _LOSSES)
    return {
        "engine_version": version("pelicun"),
        "dlml_version": version("simcenter-dlml"),
        "realizations": len(assessment.demand.sample),
        "component_groups": len(assessment.asset.cmp_marginal_params),
        "warning_count": len(assessment.log.emitted),
    }


def main() -> int:
    """Read the staged assessment and write a completion or refusal record."""
    directory = Path.cwd()
    started = time.monotonic()
    metrics = {"module": "pelicun", "status": "error", "correct_end": False}
    # The assessment runs in this process, so the stop interrupts it here; there is no engine child to ask.
    signal.signal(signal.SIGTERM, _on_stop)
    try:
        for output in (_LOSSES, _PENDING_LOSSES, _METRICS, _REPORT, _WARNINGS):
            (directory / output).unlink(missing_ok=True)
        manifest = _json_object(directory / "manifest.json", "PELICUN_MANIFEST_INVALID", "Provide manifest.json.")
        case = manifest.get("case")
        if not isinstance(case, dict) or case.get("module") != "pelicun":
            raise CaseError("PELICUN_CASE_INVALID", "Declare case.module as pelicun.")
        if case.keys() - {"module", "asset", "demand"}:
            raise CaseError("PELICUN_CASE_UNKNOWN_FIELD", "Use only the declared Pelicun case fields.")
        height, curves = _asset(_staged_path(directory, case, "asset", ".json"))
        depths = _relative_depths(_staged_path(directory, case, "demand", ".csv"), height)
        metrics.update(_assess(directory, depths, curves), status="ok", correct_end=True)
    except Stopped:
        metrics.update(error_code="PELICUN_STOPPED", error="Pelicun was stopped before the assessment finished.",
                       stopped="SIGTERM")
    except CaseError as exc:
        metrics.update(error_code=exc.code, error=str(exc))
    except Exception:
        metrics.update(error_code="PELICUN_ASSESSMENT_FAILED", error="Pelicun could not assess the staged inputs.")
    if not metrics["correct_end"]:
        (directory / _PENDING_LOSSES).unlink(missing_ok=True)
        (directory / _LOSSES).unlink(missing_ok=True)
        print(metrics["error_code"])
    metrics["wall_s"] = round(time.monotonic() - started, 3)
    (directory / _METRICS).write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    return 0 if metrics["correct_end"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
