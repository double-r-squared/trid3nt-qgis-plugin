"""Stage a supplied SWMM model and publish the design storm's results."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from trid3nt_contracts import new_ulid
from trid3nt_contracts.common import Origin

from trid3nt.inputs.run_notes import journal_note
from trid3nt.runtime.bare import BareWorkflow
from trid3nt.runtime.fill import ACCEPTED, MISSING, Verdict, production
from trid3nt.runtime.workflow import Deck
from trid3nt.solver.staging import discard_run, new_rundir, stage_run
from trid3nt.sources.cache import read_object_bytes_s3

from . import authoring
from .errors import SwmmError
from .modules import SWMM

_DISPATCH = "trid3nt.engines.swmm.engine.solve_case"


class SwmmWorkflow(BareWorkflow):
    engine = "swmm"

    def open_inputs(self, case, values):
        if not values.get("inp"):
            return dict(values), {}, {}
        uri, pin = case.take(str(values["inp"]))
        return {**values, "inp": uri}, {"inp": pin}, authoring.held(case.path(uri).read_text(encoding="utf-8-sig"))

    def judged(self, state):
        refused = super().judged(state)
        if "DesignStorm" in self.steering.ASSERTED:
            given = {k for k, v in state.inputs.items() if v.state == ACCEPTED and v.value is not None}
            if "depth_inches" not in given:
                for key in ("longitude", "latitude", "return_period_years"):
                    if key not in given:
                        refused[key] = Verdict(MISSING, code="SWMM_DEPTH_UNSTATED",
                                               reason=f"State {key} for NOAA Atlas 14 or supply depth_inches.")
        return refused

    async def prepare(self, state):
        run = production(state).run
        own, _ = self.floor(state.keywords)
        keywords = {**self.steering.ASSERTED, **own}
        design = keywords.pop("DesignStorm", None)
        run_id = new_ulid()
        work = new_rundir(run_id, stem=self.engine)

        def author():
            if not str(run["inp"]).startswith("s3://"):
                raise SwmmError("Stage inp as a case file or object URI.", error_code="SWMM_INPUT_UNREAD")
            original = read_object_bytes_s3(run["inp"])
            text = authoring.override(original.decode("utf-8-sig"), keywords)
            if keywords or design:
                (work / "supplied.inp").write_bytes(original)
            if design:
                _, files = SWMM.COMPOSITES["DesignStorm"].apply(design, {**run, "inp": text})
                text = files["run.inp"]["text"]
                facts = files["run.inp"]["facts"]
                state.inputs["storm/depth"] = Verdict(ACCEPTED, facts, origin=Origin.DERIVED,
                                                      source=facts.get("source", "depth_inches"))
                journal_note(f"All subcatchments use {facts['depth_inches']} inches over {facts['duration_hours']} hours "
                             f"distributed by rain gage {facts['pattern_gage']}.")
            (work / "run.inp").write_bytes(text.encode() if keywords or design else original)

        try:
            await asyncio.to_thread(author)
            results = ["swmm.rpt", "swmm.out"]
            staged = await stage_run(work, run_id, module=self.engine, steering="run.inp", results=results,
                                     outputs=[*results, "swmm_metrics.json"], mesh_inputs=[], prefix=self.engine,
                                     sheet={}, server_facts={"name": self.name}, result_basename="swmm.out",
                                     check=authoring.check_staged_run)
            return await self.review_native(Deck(state, run_id=run_id, prefix=self.engine, staged=staged))
        except BaseException:
            await asyncio.to_thread(discard_run, run_id, self.engine, stem=self.engine)
            raise

    async def solve(self, deck):
        from .engine import solve_case
        from .modules.outputs import publish_outputs

        result = await self._solve_native(deck, solve_case)
        if "DesignStorm" in self.steering.ASSERTED:
            result.value = await publish_outputs(deck, self.name, self.template.CAPTIONS)
        return result

    def _inputs(self, run, supplied) -> dict[str, Any]:
        native = {k: v for k, v in run.inputs.items() if "/" in k}
        inputs = super()._inputs(replace(run, inputs={k: v for k, v in run.inputs.items() if k not in native}), supplied)
        return {**inputs, **{k: {"value": v.value, "origin": v.origin.value, "source": v.source}
                             for k, v in native.items()}}
