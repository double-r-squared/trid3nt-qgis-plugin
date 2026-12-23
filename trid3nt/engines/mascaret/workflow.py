"""Stage a supplied MASCARET reach, or a native deck, and publish the flood wave's results."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from typing import Any

from trid3nt_contracts import new_ulid
from trid3nt_contracts.common import Origin

from trid3nt.runtime.bare import BareWorkflow, native_assets
from trid3nt.runtime.fill import ACCEPTED, MISSING, Verdict, production
from trid3nt.runtime.workflow import Deck
from trid3nt.solver.staging import discard_run, new_rundir, stage_run
from trid3nt.sources.cache import read_object_bytes_s3

from . import authoring
from .errors import MascaretError
from .modules import MASCARET

_DISPATCH = "trid3nt.engines.mascaret.engine.solve_case"
_LAWS = ("geometry", "initial_line", "hydrograph", "rating_curve")
_NATIVE_RESULT = re.compile(r"<fichResultat>\s*([^<\s]+)\s*</fichResultat>")
_SELF_NAME = re.compile(r"<fichMotsCles>\s*([^<\s]+)\s*</fichMotsCles>")


class MascaretWorkflow(BareWorkflow):
    engine = "mascaret"

    def open_inputs(self, case, values):
        values, pins, held = super().open_inputs(case, values)
        for name in (*_LAWS, "steering"):
            if values.get(name):
                values[name], pins[name] = case.take(str(values[name]))
        return values, pins, held

    def judged(self, state):
        refused = super().judged(state)
        given = {k for k, v in state.inputs.items() if v.state == ACCEPTED and v.value is not None}
        if "FloodWave" not in self.steering.ASSERTED:
            if "steering" not in given:
                refused["steering"] = Verdict(MISSING, code="MASCARET_STEERING_UNSTATED", reason="State steering, the .xcas of the deck.")
            return refused
        for name in ("geometry", "initial_line", "hydrograph", "reach"):
            if name not in given:
                refused[name] = Verdict(MISSING, code=f"MASCARET_{name.upper()}_UNSTATED", reason=f"State {name}.")
        if not given & {"rating_curve", "normal_depth"}:
            refused["rating_curve"] = Verdict(MISSING, code="MASCARET_DOWNSTREAM_UNSTATED",
                                              reason="State rating_curve, or normal_depth as true; the downstream level is the reach's to state.")
        return refused

    async def prepare(self, state):
        run = production(state).run
        own, _ = self.floor(state.keywords)
        keywords = {**self.steering.ASSERTED, **own}
        wave = keywords.pop("FloodWave", None)
        run_id = new_ulid()
        work = new_rundir(run_id, stem=self.engine)

        def author():
            if wave:
                texts = {name: (read_object_bytes_s3(run[name]).decode("latin-1") if run.get(name) else None)
                         for name in _LAWS}
                _, files = MASCARET.COMPOSITES["FloodWave"].apply({**wave, "keywords": keywords}, {**run, **texts})
                for name, row in files.items():
                    (work / name).write_bytes(row["text"].encode("latin-1"))
                state.inputs["deck/reach"] = Verdict(ACCEPTED, files[authoring.STEERING]["facts"], origin=Origin.DERIVED,
                                                     source=authoring.STEERING)
                return authoring.STEERING, [authoring.RESULT]
            if keywords:
                raise MascaretError("State keywords through a template: a supplied native deck is solved as written.",
                                    error_code="MASCARET_KEYWORD_UNUSED")
            text = read_object_bytes_s3(run["steering"]).decode("latin-1")
            # The deck names itself (fichMotsCles); the case's copy carries a content name.
            name = (_SELF_NAME.search(text) or [None, authoring.STEERING])[1]
            native_assets(work, {name: run["steering"], **run.get("files", {})})
            found = _NATIVE_RESULT.findall(text)
            if len(found) != 1:
                raise MascaretError("The deck names one results file, fichResultat.", error_code="MASCARET_RESULT_UNNAMED")
            return name, found

        try:
            steering, results = await asyncio.to_thread(author)
            staged = await stage_run(work, run_id, module=self.engine, steering=steering, results=results,
                                     outputs=[*results, "mascaret_metrics.json"], mesh_inputs=[], prefix=self.engine,
                                     sheet={}, server_facts={"name": self.name}, result_basename=results[0],
                                     check=authoring.check_staged_run)
            return await self.review_native(Deck(state, run_id=run_id, prefix=self.engine, staged=staged))
        except BaseException:
            await asyncio.to_thread(discard_run, run_id, self.engine, stem=self.engine)
            raise

    async def solve(self, deck):
        from .engine import solve_case
        from .modules.outputs import publish_outputs

        result = await self._solve_native(deck, solve_case)
        if "FloodWave" in self.steering.ASSERTED:
            result.value = await publish_outputs(deck, self.name, self.template.CAPTIONS)
        return result

    def _inputs(self, run, supplied) -> dict[str, Any]:
        native = {k: v for k, v in run.inputs.items() if "/" in k}
        inputs = super()._inputs(replace(run, inputs={k: v for k, v in run.inputs.items() if k not in native}), supplied)
        return {**inputs, **{k: {"value": v.value, "origin": v.origin.value, "source": v.source}
                             for k, v in native.items()}}
