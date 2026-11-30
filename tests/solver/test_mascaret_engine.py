import json

from trid3nt.solver.solver import LOCAL_SOLVER_SPEC_REGISTRY, load_engine


def test_mascaret_loads_by_solver_name_and_requires_the_native_verdict(tmp_path, monkeypatch):
    monkeypatch.delenv("TRID3NT_TELEMAC_IMAGE", raising=False)
    load_engine("mascaret")
    spec = LOCAL_SOLVER_SPEC_REGISTRY["mascaret"]()
    assert spec.network == "none"
    assert spec.image(tmp_path)[0] == "trid3nt-local/telemac:latest"
    classify = spec.classify_exit
    assert classify(tmp_path, 0)[:2] == ("error", 2)

    metrics = tmp_path / "mascaret_metrics.json"
    outcome = {"status": "ok", "correct_end": True}
    metrics.write_text(json.dumps(outcome))
    assert classify(tmp_path, 0)[:2] == ("error", 2)

    outcome["verdict"] = "FIN CORRECTE DU CALCUL"
    metrics.write_text(json.dumps(outcome))
    assert classify(tmp_path, 1)[:2] == ("error", 1)
    assert classify(tmp_path, 0) == ("ok", 0, None, outcome)
