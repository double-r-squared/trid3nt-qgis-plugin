"""ISOLATED SYNTHETIC VERIFICATION - no physical result or live solver."""

import json
import runpy
from types import SimpleNamespace

import pytest

from trid3nt import case
from trid3nt.assist.codegen import assessment_script
from trid3nt.engines.pelicun import assessment as eq
from trid3nt.engines.pelicun.errors import PelicunError
from trid3nt.workspace.run_messages import RunInstruction
from trid3nt_contracts import new_ulid


def field():
    return [{"geometry": {"type": "Point", "coordinates": [x, y]},
             "properties": {"value": pga, "measure": "PGA", "unit": "g"}}
            for x, y, pga in [(0, 0, 0.1), (1, 0, 0.4), (0, 1, 0.5)]]


def test_sampling():
    assert eq.sample(field(), [[0.8, 0.1], [0.1, 0.1]]) == [0.4, 0.1]
    with pytest.raises(PelicunError, match="covering"):
        eq.sample(field(), [[1, 1]])
    sites = field()
    sites[0]["properties"]["unit"] = "cm/s"
    with pytest.raises(PelicunError, match="PGA"):
        eq.sample(sites, [[0, 0]])


def test_script_requires_finished_product(tmp_path):
    c = case(tmp_path)
    (tmp_path / "case.py").write_text("# upstream")
    run_id = new_ulid()
    script = assessment_script(c, run_id=run_id, bbox=[0, 0, 1, 1], classifications={})
    assert script.name == "assessment.py" and (tmp_path / "case.py").read_text() == "# upstream"
    RunInstruction(case=None, run_id=new_ulid(), script=script.name)
    with pytest.raises(PelicunError) as error:
        runpy.run_path(str(script), run_name="__main__")
    assert error.value.error_code == "PELICUN_UPSTREAM_REQUIRED"
    assert "openquake_scenario_shaking" in error.value.hint


def test_script_stages_and_publishes(tmp_path, monkeypatch):
    from trid3nt.solver import solver
    from trid3nt import settings

    c = case(tmp_path)
    upstream = new_ulid()
    uri = f"runs/{upstream}/gmf-PGA.geojson"
    path = c.path(uri)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"features": field()}))
    record = dict(run_id=upstream, template="openquake_scenario_shaking", engine="openquake",
                  stop={"reason": "end"}, outputs=[{"uri": uri}], correct_end=False)
    journal = tmp_path / "runs/run_journal.jsonl"
    journal.write_text(json.dumps(record))
    with pytest.raises(PelicunError):
        eq.shaking(c, upstream)
    journal.write_text(json.dumps(dict(record, correct_end=True)) + "\n")
    frame = SimpleNamespace(itertuples=lambda: iter([
        SimpleNamespace(fd_id=i, geometry=SimpleNamespace(x=x, y=0.1), val_struct=100, occtype="RES1-1SNB",
                        num_story=1) for i, x in [(12, 0.1), (13, 0.8)]]))
    monkeypatch.setattr(eq, "inventory", lambda c, bbox: frame)
    original = settings.setting
    monkeypatch.setattr(settings, "setting", lambda name: 1 if name == "CONTAINER_CORES" else original(name))

    async def solve(*, run_id, manifest_uri, **kwargs):
        manifest = json.loads(c.path(manifest_uri).read_text())
        files = {f["dest"]: c.path(f["gs_uri"]).read_text() for f in manifest["inputs"]}
        assert files["demand.csv"].splitlines() == ["fd_id,PGA", "12,0.1", "13,0.4"]
        assert json.loads(files["asset.json"])["Buildings"]["12"]["OccupancyClass"] == "RES1"
        path = c.path(f"runs/{run_id}/pelicun_losses.csv")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fd_id,DS0,DS1,DS2,DS3,DS4,DS5,Cost\n13,0,0,1,0,0,0,10\n12,0,1,0,0,0,0,2\n")
        return SimpleNamespace(status="complete"), run_id

    monkeypatch.setattr(solver, "dispatch_and_wait", solve)
    labels = {key: dict(StructureType="W1", DesignLevel="Moderate-Code") for key in ("12", "13")}
    script = assessment_script(c, run_id=upstream, bbox=[0, 0, 1, 1], classifications=labels)
    result = runpy.run_path(str(script), run_name="__main__")["result"]
    features = json.loads(c.path(result.outputs[0]["uri"]).read_text())["features"]
    assert features[0]["geometry"]["coordinates"] == [0.8, 0.1]
    assert features[0]["properties"]["DS2"] == 1 and features[0]["properties"]["Cost"] == 10
    assert result.charts["aggregate_repair_cost"]["vega_lite_spec"]["data"]["values"][0]["USD"] == 12
