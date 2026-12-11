"""A native PEST++ control file with a stated, installed trial adapter."""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any, Mapping

from trid3nt_contracts import new_ulid

from trid3nt.inputs.input import Input, hydrate
from trid3nt.inputs.slots import LEVEL, OBSERVE, RUN

from ...runtime.bare import BareWorkflow, Declared, native_assets, native_files, native_name
from ...runtime.fill import Fill, REJECTED, Verdict, production
from ...runtime.module import keyword_floor
from ...runtime.workflow import Deck, RunResult
from ...solver.staging import discard_run, new_rundir
from .assimilation import AssimilateWorkflow
from .authoring.control import Parameter, write_control
from .errors import PestppError
from .staging import CONTROL_FILENAME, stage_study
from .modules import PESTPP
from .modules.module import module_input_dir
from .optimization import OptimizeWorkflow
from .tradeoff import TradeoffWorkflow
from .workflow import ENGINES, PestppWorkflow, piece

_TOOLS = frozenset(("glm", "ies", "sen", "swp", "opt", "mou", "da", "sqp"))
_DISPATCH = "trid3nt.engines.pestpp.engine.solve_case"


@dataclass(frozen=True)
class _Observation:
    name: str
    value: float
    weight: float
    group: str


def _table(rows: Any, fields: dict[str, type]) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or not rows:
        raise PestppError(f"State a nonempty table with {', '.join(fields)}.",
                          error_code="PESTPP_NATIVE_TABLE")
    taken = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != fields.keys():
            raise PestppError(f"Each row must state {', '.join(fields)}.",
                              error_code="PESTPP_NATIVE_TABLE")
        result = {}
        for key, expected in fields.items():
            value = row[key]
            if expected is float and (isinstance(value, bool) or not isinstance(value, (float, int))
                                      or not math.isfinite(value)):
                raise PestppError(f"State a finite number for {key}.", error_code="PESTPP_NATIVE_TABLE")
            if expected is str and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value)):
                raise PestppError(f"State a PEST++ identifier for {key}.", error_code="PESTPP_NATIVE_TABLE")
            result[key] = expected(value)
        taken.append(result)
    return taken


def _parameters(rows: Any) -> list[Parameter]:
    states = _table(rows, {"PARNME": str, "PARVAL1": float, "PARLBND": float, "PARUBND": float, "PARGP": str,
                           "PARTRANS": str, "PARCHGLIM": str, "SCALE": float, "OFFSET": float})
    result = []
    for row in states:
        position = row["PARVAL1"]
        transform = row["PARTRANS"]
        limit = row["PARCHGLIM"]
        if not row["PARLBND"] <= position <= row["PARUBND"] or (
                transform == "log" and row["PARLBND"] <= 0):
            raise PestppError("State PARVAL1 within PARLBND and PARUBND, positive for a log transform.",
                              error_code="PESTPP_NATIVE_PARAMETER")
        result.append(Parameter(row["PARNME"], position, row["PARLBND"], row["PARUBND"], row["PARGP"],
                                transform=transform, change_limit=limit, scale=row["SCALE"], offset=row["OFFSET"]))
    return result


def _observations(rows: Any) -> list[_Observation]:
    stated = _table(rows, {"OBSNME": str, "OBSVAL": float, "WEIGHT": float, "OBGNME": str})
    if any(row["WEIGHT"] < 0 for row in stated):
        raise PestppError("State each observation's nonnegative WEIGHT.", error_code="PESTPP_NATIVE_OBSERVATION")
    return [_Observation(row["OBSNME"], row["OBSVAL"], row["WEIGHT"], row["OBGNME"]) for row in stated]


def _pairs(value: Any, name: str) -> list[tuple[str, str]]:
    if not isinstance(value, Mapping) or not value:
        raise PestppError(f"State the file pairs for {name}.", error_code="PESTPP_NATIVE_INTERFACE")
    return [(native_name(pest), native_name(model)) for pest, model in value.items()]


def _single_line(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return all(_single_line(item) for item in value)
    return not isinstance(value, str) or not any(char in value for char in "\r\n\0")


class BarePestppWorkflow(BareWorkflow):
    engine = "pestpp"

    def judged(self, state: Fill) -> dict[str, Verdict]:
        refused = super().judged(state)
        for key, allowed, code in (("tool", _TOOLS, "PESTPP_TOOL_UNKNOWN"),
                                   ("trial", ENGINES, "PESTPP_ENGINE_UNCALIBRATED")):
            verdict = state.inputs.get(key)
            if verdict and not (isinstance(verdict.value, str) and verdict.value in allowed):
                refused[key] = Verdict(REJECTED, code=code, reason=f"State {key} as one of {', '.join(sorted(allowed))}.")
        return refused

    async def prepare(self, state: Fill) -> Deck:
        env = production(state)
        run = env.run
        tool, trial = run["tool"], run["trial"]
        parameters, observations = _parameters(run["parameters"]), _observations(run["observations"])
        templates, instructions = _pairs(run["templates"], "templates"), _pairs(run["instructions"], "instructions")
        files = native_files(run["files"])
        options, _ = keyword_floor(self.wrappers(), state.keywords)
        if not all(_single_line(value) for value in options.values()):
            raise PestppError("Each native control option must fit on one line.", error_code="PESTPP_NATIVE_OPTION")
        adapter = piece(trial)
        if trial == "telemac":
            steering = native_name(run.get("trial_steering"))
            if not re.fullmatch(r"[A-Za-z0-9_.-]+\.cas", steering) or steering not in files:
                raise PestppError("State trial_steering as a staged TELEMAC-2D steering filename.",
                                  error_code="PESTPP_NATIVE_STEERING")
            command = adapter.command(SimpleNamespace(module="telemac2d", steering=steering))
        else:
            command = adapter.command(None)
            if "mfsim.nam" not in files:
                raise PestppError("Stage mfsim.nam for the MODFLOW trial.", error_code="PESTPP_NATIVE_STEERING")
        for parameter in parameters:
            self.steering.slot("PARTRANS").check(parameter.transform)
            self.steering.slot("PARCHGLIM").check(parameter.change_limit)
        working_id = new_ulid()
        path = new_rundir(working_id, stem=self.engine)
        try:
            await asyncio.to_thread(native_assets, path, files)
            await asyncio.to_thread(
                write_control, path, name=CONTROL_FILENAME, parameters=parameters,
                observations=observations, templates=templates, instructions=instructions,
                command=command, stated=options)
            staged = await stage_study(path, tool=tool, control=CONTROL_FILENAME, name=self.name, model=trial)
        finally:
            await asyncio.to_thread(discard_run, working_id, self.engine, stem=self.engine)
        try:
            return await self.review_native(Deck(state, run_id=staged["run_id"], prefix=self.engine, staged=staged))
        except BaseException:
            await asyncio.to_thread(discard_run, staged["run_id"], self.engine, stem=self.engine)
            raise

    async def solve(self, deck: Deck) -> RunResult:
        from .engine import solve_case

        return await self._solve_native(deck, solve_case)


_ASSIMILATE = {
    "files": Input(type=dict, desc=(
            "Pinned native MODFLOW 6 simulation files by deck filename including mfsim.nam, with the PEST++ "
            "template and instruction files the parameters and observations read and write.")),
    "model": Input(type=str, desc="The GWF model name in the MODFLOW 6 simulation."),
    "cycles": Input(type=list[dict], desc=(
            "Ordered, non-overlapping cycle windows. Each states id (zero-based integer), period (one-based MODFLOW "
            "6 stress period) and optionally length in days, which must equal that TDIS period.")),
    "parameters": Input(type=list[dict], desc=(
            "Parameters by name with template, model_file, value, lower and upper bounds, group, transform "
            "(log, none or fixed), cycle (-1 or a cycle id) and source. A fixed cycle=-1 parameter with state true "
            "is a dynamic state and needs a linked observation.")),
    "observations": Input(type=list[dict], desc=(
            "Observations by name with instruction, model_file, group, value, weight, cycle (-1 or a cycle id) and "
            "source. Optional values and weights map cycle ids to per-cycle values; state_par_link names the state "
            "parameter a state observation evolves.")),
    "options": Input(type=dict, stated_only=True, desc=(
            "PEST++ DA controls by their own names, such as da_num_reals, noptmax, da_use_mda and ies_no_noise. "
            "The three cycle tables are the study's own.")),
    "command": Input(type=str, stated_only=True, desc=(
            "The trial command the study runs, mf6 unstated. State a Python wrapper where a trial applies its "
            "templates through a script before mf6.")),
}

_CALIBRATE = {
    "run": Input(RUN, desc=(
            "The finished run whose parameters are tuned: its run id, or the handle the case shows for one of its "
            "layers; unstated, this case's finished run, the newest offered where it holds several. Its deck, mesh "
            "and frame are the study's model."), coercion=MappingProxyType({"engines": ENGINES})),
    "parameters": Input(desc=(
            "What a MODFLOW run is tuned by, each value by its MF6 name: {NPF_K: {lower: 0.1, upper: 10, source: "
            "\"...\"}} is a multiplier on the run's own array or list column, bounded by factors; lower_value and "
            "upper_value bound it in the run's own unit. A name is PACKAGE_VARIABLE as the engine's dictionary spells "
            "it (NPF_K, RIV_COND, RIV_STAGE, DRN_COND, WEL_Q, SFR_RHK, MST_POROSITY ...). Any REAL array or list column "
            "is tunable; an integer flag, a string or a keyword refuses naming it. NPF_K@3 tunes layer 3 alone; a run "
            "with two packages of one kind is named by its name-file instance (RIV_1_COND). \"zones\": [{cells: [...]}] "
            "(reaches, wells, layers or a polygon in the run's grid) gives one parameter per zone and leaves every "
            "other row as written; zones that overlap refuse. \"pilot_points\": {} lays an array by pyEMU pilot points "
            "on every layer, or on @N alone. State bounds and zones with their source. A TELEMAC run tunes any REAL "
            "keyword its active module dictionaries declare - the host .cas and each body COUPLING WITH names (WAQTEL, "
            "GAIA, KHIONE, TOMAWAC) - by identifier or qualified name (waqtel: K2_REAERATION_COEFFICIENT), whole or "
            "@N for one list entry; an INTEGER, LOGICAL, STRING or file keyword refuses. FRICTION_COEFFICIENT, the "
            "FORMATTED_DATA_FILE_2 scatter map (CN2 or KS) and BOTTOM are spatial: state zones of mesh nodes, lon/lat "
            "polygons (EPSG:4326 unless a crs is stated) or friction zone ids, or lay them by \"pilot_points\" over the "
            "mesh.")),
    "tune": Input().stated(),
    "stages": Input(type=list[str], desc=(
            "Stages in order: screen, calibrate, resolve. Omit a stage to skip it. Resolve requires prior calibration. "
            "Unstated, screen only when tune is smaller than the number named, then calibrate and resolve.")).stated(),
    "parameter_data": Input(type=dict, desc=(
            "PEST++ parameter table values by authored PARNME. Columns: PARNME, PARTRANS, PARCHGLIM, PARVAL1, "
            "PARLBND, PARUBND, PARGP, SCALE, OFFSET, DERCOM, PARTIED. Native values in PEST coordinates.")).stated(),
    "method": Input(),
    "sigma": Input().stated(),
    "balance": Input().stated(),
    "observe": Input(OBSERVE, desc=(
            "The wells the run is held to: a point layer of wells reporting their water level; unfilled, every "
            "measured groundwater level the source reports over the run's ground. A depth below the land surface "
            "is read as a head at the well's cell, an elevation only on the run's own frame; a MODFLOW run's.")).find(
            "groundwater level", geometry="point", every=True),
    "gauges": Input(LEVEL, desc=(
            "The gauges a TELEMAC run is held to: a point layer of gauges reporting their water level; unfilled, "
            "every gauge the source reports over the run's ground. Each reading is lifted onto the run's own frame "
            "and held against the free surface at the run's end, at the node the run's point read lands the gauge "
            "on; a gauge the mesh does not hold is left out and said.")).find(
            "water level series", geometry="point", every=True),
}

_OPTIMIZE = {
    "files": Input(type=dict, desc="Pinned native simulation files by deck filename, including mfsim.nam."),
    "model": Input(type=str, desc="The GWF model name in the MODFLOW 6 simulation."),
    "decisions": Input(type=list[dict], desc=(
            "Decisions by name with package, one-based period and native cellid, lower and upper rate bounds and source.")),
    "objective": Input(type=dict, desc=(
            "One native OBS forecast with name, type, id, optional id2, package and model, one-based period and step, "
            "units and source. State sense as min or max.")),
    "constraints": Input(type=list[dict], desc=(
            "Native OBS forecasts with the same selectors and source as the objective. State sense as <= or >= "
            "and limit in the forecast's units.")),
    "iterations": Input(type=int, desc="Positive number of PESTPP-OPT iterations."),
}

_TRADEOFF = {
    "files": Input(type=dict, desc="Pinned native simulation files by deck filename, including mfsim.nam."),
    "model": Input(type=str, desc="The GWF model name in the MODFLOW 6 simulation."),
    "decisions": Input(type=list[dict], desc=(
            "Decisions by name with package, one-based period and native cellid, lower and upper rate bounds and source.")),
    "objectives": Input(type=list[dict], desc=(
            "Two or more native OBS forecasts with name, type, id, optional id2, package and model, one-based period "
            "and step, units and source. State each sense as min or max.")),
    "constraints": Input(type=list[dict], stated_only=True, desc=(
            "Optional native OBS forecasts with the same selectors and source as the objectives. State each sense as "
            "<= or >= and its limit in the forecast's units.")),
    "generations": Input(type=int, desc="Positive number of PESTPP-MOU generations (noptmax)."),
    "population": Input(type=int, desc="Positive PESTPP-MOU population size."),
    "generator": Input(type=str, desc="PESTPP-MOU generator: de, pso, sbx, pm or simplex."),
    "seed": Input(type=int, desc="Unsigned integer seed for PEST++'s random number generator (rand_seed)."),
}

#: The values of a study carry their schema and prose in the dictionary's `calibrate` section.
_CALIBRATE = {row.name: row for row in hydrate(
    tuple(replace(row, name=name) for name, row in _CALIBRATE.items()), (module_input_dir(), PESTPP.MODULE), "calibrate")}

_CAPTIONS = {"phi": "objective function per iteration",
             "fit": "simulated against observed",
             "residuals": "simulated minus observed",
             "parameters": "calibrated multipliers"}

_PESTPP = {
    "tool": Input(type=str, desc="The PEST++ executable suffix."),
    "trial": Input(type=str, desc="Installed trial adapter, modflow or telemac."),
    "trial_steering": Input(type=str, desc="Staged TELEMAC-2D steering filename for the trial.").stated(),
    "files": Input(type=dict, desc="Native trial files by their deck names and staged URIs."),
    "parameters": Input(type=list[dict], desc="Parameter table with PARNME, PARVAL1, PARLBND, PARUBND, PARGP, PARTRANS, PARCHGLIM, SCALE and OFFSET."),
    "observations": Input(type=list[dict], desc="Observation table with OBSNME, OBSVAL, WEIGHT and OBGNME."),
    "templates": Input(type=dict, desc="Template-to-model input file pairs."),
    "instructions": Input(type=dict, desc="Instruction-to-model output file pairs."),
}
_ENTRIES = Path(__file__).with_name("entries.yaml")

#: The entries of the engine, by name: the native control file and the four studies over a native or a finished run.
DECLARED = {row.name: row for row in (
    Declared("pestpp", BarePestppWorkflow, _PESTPP, PESTPP, entries=_ENTRIES),
    Declared("assimilate", AssimilateWorkflow, _ASSIMILATE, PESTPP, entries=_ENTRIES),
    Declared("optimize", OptimizeWorkflow, _OPTIMIZE, PESTPP, entries=_ENTRIES),
    Declared("tradeoff", TradeoffWorkflow, _TRADEOFF, PESTPP, entries=_ENTRIES),
    Declared("calibrate", PestppWorkflow, _CALIBRATE, declares={"CAPTIONS": _CAPTIONS}, entries=_ENTRIES),
)}
