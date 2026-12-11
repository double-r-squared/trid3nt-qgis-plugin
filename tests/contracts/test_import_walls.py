"""Each subsystem loads only when it is used: what a fresh interpreter holds after one import, one model, one call.

Every scenario runs in its own interpreter and reads ``sys.modules`` afterwards, so an eager import anywhere
on the path shows as a module that should not be there. The registry itself is one registry: reading every
declared tool registers exactly the tools the declarations name.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

ENGINES = ("epanet", "geoclaw", "modflow", "pestpp", "swmm", "telemac")

#: Twice the measured import time of ``from trid3nt import case`` (0.22 s on the reference box), loose
#: enough for a loaded machine and tight enough that an eager subsystem import cannot hide.
CASE_IMPORT_CEILING_S = 0.45

#: Twice the measured time of opening a case and making a model over a template (0.33 s).
CASE_MODEL_CEILING_S = 0.7


def _loaded(code: str) -> tuple[set[str], dict]:
    """The module names a fresh interpreter holds after ``code``, and what ``code`` printed as JSON."""
    script = textwrap.dedent(code) + textwrap.dedent("""
        import json as _json, sys as _sys
        print("\\n@@" + _json.dumps({"modules": sorted(_sys.modules), "out": globals().get("OUT")}))
        """)
    done = subprocess.run([sys.executable, "-c", script], cwd=REPO, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    payload = json.loads(done.stdout.rsplit("@@", 1)[1])
    return set(payload["modules"]), payload["out"]


def _under(modules: set[str], prefix: str) -> list[str]:
    return sorted(name for name in modules if name == prefix or name.startswith(prefix + "."))


def _engines(modules: set[str]) -> set[str]:
    return {name.split(".")[2] for name in modules if name.startswith("trid3nt.engines.")}


def _fetcher_modules(modules: set[str]) -> list[str]:
    """Any module of a source: a group's row or the router that serves them, beyond the two package roots."""
    return sorted(name for name in modules
                  if name.startswith("trid3nt.sources.") and name not in ("trid3nt.sources.declared",))


def test_an_engine_imports_alone() -> None:
    modules, _ = _loaded("import trid3nt.engines.modflow.engine")
    assert _engines(modules) == {"modflow"}
    assert _fetcher_modules(modules) == []
    assert _under(modules, "trid3nt.mesh") == []
    assert not any(name.split(".")[0] == "oceanmesh" for name in modules)


def test_the_workspace_loads_no_engine_until_a_model_is_made() -> None:
    modules, _ = _loaded("""
        from trid3nt import case
        import trid3nt.workspace
        """)
    assert _engines(modules) == set()
    assert _fetcher_modules(modules) == []


def test_a_model_loads_its_own_engine_and_no_fetcher() -> None:
    modules, _ = _loaded("""
        import tempfile
        from trid3nt import case
        case(tempfile.mkdtemp()).model("modflow_water_table")
        """)
    assert _engines(modules) == {"modflow"}
    assert _fetcher_modules(modules) == []
    assert "trid3nt.mesh.meshers.om2d" not in modules
    assert not any(name.split(".")[0] == "oceanmesh" for name in modules)


def test_the_registry_names_every_tool_and_imports_no_fetcher() -> None:
    modules, out = _loaded("""
        import trid3nt.tools as tools
        from trid3nt.entries import CATALOGS
        OUT = {"names": len(tools.TOOL_REGISTRY), "source": "usgs.three_dep.one_3_arcsec" in CATALOGS["source"],
               "tool": "usgs.three_dep.one_3_arcsec" in tools.TOOL_REGISTRY}
        """)
    assert out == {"names": 10, "source": True, "tool": False}
    assert _fetcher_modules(modules) == []
    assert _engines(modules) == set()
    assert _under(modules, "trid3nt.templates") == []


def test_reading_a_source_imports_only_that_source() -> None:
    modules, _ = _loaded("""
        from trid3nt.entries import CATALOGS
        CATALOGS["source"]["mrlc.nlcd"]
        """)
    hooks = {name for name in modules if name.endswith(".hooks") and name.startswith("trid3nt.sources.")
             and not name.startswith("trid3nt.sources._router.")}
    assert hooks == {"trid3nt.sources.mrlc.nlcd.hooks"}
    assert _engines(modules) == set()


def test_a_mesher_loads_by_name() -> None:
    modules, _ = _loaded("from trid3nt.mesh.meshers import om2d")
    meshers = {name for name in modules if name.startswith("trid3nt.mesh.meshers.")}
    assert meshers == {"trid3nt.mesh.meshers.om2d"}
    assert not any(name.split(".")[0] == "oceanmesh" for name in modules)


def test_the_mesh_front_loads_no_mesher_until_one_is_asked_for() -> None:
    modules, out = _loaded("""
        import trid3nt.mesh.tool as tool
        from trid3nt.mesh.meshers import registered_meshers
        OUT = list(registered_meshers())
        """)
    assert out == ["claw_grid", "gridgen", "om2d", "reg_grid", "triangle", "voronoi"]
    assert "trid3nt.mesh.meshers.om2d" not in modules
    assert not any(name.split(".")[0] == "oceanmesh" for name in modules)


def test_the_inputs_wall_holds() -> None:
    modules, _ = _loaded("import trid3nt.inputs.bed")
    assert _under(modules, "trid3nt.runtime") == []
    assert _under(modules, "trid3nt.engines") == []


def test_reading_every_declared_tool_registers_exactly_the_declared_names() -> None:
    from trid3nt.entries import CATALOGS
    from trid3nt.tools import TOOL_REGISTRY
    from trid3nt.tools.rows import TOOL_ROWS

    declared = dict(TOOL_ROWS)
    assert len(declared) == len(TOOL_ROWS)
    TOOL_REGISTRY.load_all()
    assert [name for name in TOOL_REGISTRY if name in declared] == list(declared)
    for name, module in TOOL_ROWS:
        assert TOOL_REGISTRY[name].module == module
    for catalog in CATALOGS.values():
        names = set(catalog)
        catalog.load_all()
        assert set(catalog) == names and names.isdisjoint(TOOL_REGISTRY)


def test_a_source_row_is_named_by_its_directory() -> None:
    from trid3nt.sources._router.registration import get_spec
    from trid3nt.sources.declared import source_rows

    for name in source_rows():
        assert get_spec(name).name == name


def test_a_declared_name_whose_module_registers_nothing_refuses_by_name() -> None:
    from trid3nt.tools import TOOL_REGISTRY, ToolRegistrationError

    TOOL_REGISTRY.declare("zz_undeclared_probe", lambda: None)
    try:
        with pytest.raises(ToolRegistrationError, match="zz_undeclared_probe"):
            TOOL_REGISTRY["zz_undeclared_probe"]
    finally:
        del TOOL_REGISTRY["zz_undeclared_probe"]


def test_importing_the_case_front_stays_under_its_ceiling() -> None:
    best = min(_timed_import() for _ in range(3))
    assert best < CASE_IMPORT_CEILING_S, f"from trid3nt import case took {best:.2f}s"


def test_making_a_model_stays_under_its_ceiling() -> None:
    code = ("import time, tempfile; t = time.perf_counter(); from trid3nt import case; "
            "case(tempfile.mkdtemp()).model('modflow_water_table'); print(time.perf_counter() - t)")
    best = min(_timed(code) for _ in range(3))
    assert best < CASE_MODEL_CEILING_S, f"a model over a template took {best:.2f}s"


def _timed_import() -> float:
    return _timed("import time; t = time.perf_counter(); from trid3nt import case; print(time.perf_counter() - t)")


def _timed(code: str) -> float:
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return float(done.stdout.strip().splitlines()[-1])
