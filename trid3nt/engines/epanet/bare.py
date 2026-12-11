"""An EPANET network loaded through its native ``.inp`` and solved as it stands."""

from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path
from typing import Any, Mapping

from trid3nt_contracts import new_ulid
from trid3nt_contracts.common import Origin

from trid3nt.inputs.input import Input
from trid3nt.sources.cache import read_object_bytes_s3

from ...runtime.bare import NATIVE_EPSG, BareWorkflow, Declared
from ...runtime.fill import ACCEPTED, MISSING, Fill, Verdict, production
from ...runtime.workflow import Deck, RunResult
from ...solver.staging import discard_run, new_rundir, stage_run
from .authoring import native
from .authoring.staged_check import check_staged_run
from .errors import EpanetError
from .modules import EPANET

_DISPATCH = "trid3nt.engines.epanet.engine.solve_case"

NATIVE_INP = Input(type=str, desc=(
    "The EPANET network: an .inp file on the SDK, or the URI of a staged .inp. The file is the model; "
    "the keyword floor overrides only the [OPTIONS], [TIMES], [REPORT] and [ENERGY] keywords it names.")).stated()


class BareEpanetWorkflow(BareWorkflow):
    engine = "epanet"

    #: Whether the run places the network on a map; a template that publishes node and link layers states it.
    georeferenced = False

    def open_inputs(self, case: Any, values: Mapping[str, Any]) -> tuple[dict, dict, dict]:
        source = values.get("inp")
        if not source:
            return super().open_inputs(case, values)
        uri, pin = case.take(str(source))
        text = case.path(uri).read_text(encoding="utf-8", errors="replace")
        return {**values, "inp": uri}, {"inp": pin}, native.held(text)

    def judged(self, state: Fill) -> dict[str, Verdict]:
        refused = super().judged(state)
        if "inp" not in state.inputs:
            refused["inp"] = Verdict(MISSING, code="EPANET_NETWORK_UNSTATED",
                                     reason="State the network as inp: an EPANET .inp file.")
        return refused

    async def prepare(self, state: Fill) -> Deck:
        env = production(state)
        run_id = new_ulid()
        work = new_rundir(run_id, stem=self.engine)
        own, _ = self.floor(state.keywords)
        supplied = env.run.get("inp")

        def author() -> bytes:
            if not isinstance(supplied, str) or not supplied.startswith("s3://"):
                raise EpanetError("inp must be an uploaded object or case file.", error_code="EPANET_INPUT_UNREAD")
            original = read_object_bytes_s3(supplied)
            if own:
                (work / "supplied.inp").write_bytes(original)
                authored = native.override(original.decode("utf-8", errors="replace"), own).encode("utf-8")
            else:
                authored = original
            (work / "run.inp").write_bytes(authored)
            return original

        try:
            original = await asyncio.to_thread(author)
            for identifier, value in native.held(original.decode("utf-8", errors="replace")).items():
                slot = native.keyword_slots()[identifier]
                if identifier not in own:
                    state.inputs[f"inp/{slot.rubrique[0]}: {slot.keyword}"] = Verdict(
                        ACCEPTED, value, origin=Origin.FILE, source=supplied)
            staged = await stage_run(
                work, run_id, module="epanet", steering="run.inp", results=["epanet.rpt", "epanet.out"],
                outputs=["epanet.rpt", "epanet.out", "epanet_metrics.json"], mesh_inputs=[],
                prefix=self.engine, sheet={}, server_facts={"name": self.name},
                result_basename="epanet.out",
                check=partial(check_staged_run, epsg=env.run.get("epsg"), georeferenced=self.georeferenced))
            return await self.review_native(Deck(state, run_id=run_id, prefix=self.engine, staged=staged))
        except BaseException:
            await asyncio.to_thread(discard_run, run_id, self.engine, stem=self.engine)
            raise

    async def solve(self, deck: Deck) -> RunResult:
        from .engine import solve_case

        return await self._solve_native(deck, solve_case)

    def _inputs(self, run: RunResult, supplied: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        from dataclasses import replace

        native_rows = {name: verdict for name, verdict in run.inputs.items() if "/" in name}
        inputs = super()._inputs(replace(run, inputs={name: verdict for name, verdict in run.inputs.items()
                                                     if name not in native_rows}), supplied)
        return {**inputs, **{name: {"value": row.value, "origin": row.origin.value, "source": row.source}
                             for name, row in native_rows.items()}}


DECLARED = {"epanet": Declared(
    "epanet", BareEpanetWorkflow, {"inp": NATIVE_INP, "epsg": NATIVE_EPSG}, EPANET,
    entries=Path(__file__).with_name("entries.yaml"))}
