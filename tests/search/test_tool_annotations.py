"""The session tool registry remains populated."""

from trid3nt.tools import get_registered_tools


def test_the_model_surface_contains_every_command():
    from trid3nt_server.main import _import_tools_registry
    from trid3nt_server.server.dispatch.helpers import _default_declarable_registry

    _import_tools_registry()
    assert len(get_registered_tools()) == 11
    assert set(_default_declarable_registry()) == {
        "search", "pick", "help", "run", "wait", "build_mesh", "probe_point", "generate_chart",
        "restyle_layer", "read_run_diagnostics"}



def test_processing_entries_are_separate_from_the_tool_registry():
    from trid3nt.entries import CATALOGS

    names = {entry.metadata.name for entry in get_registered_tools()}
    assert {"run_qgis_algorithm", "run_pyqgis"}.isdisjoint(names)
    for name in ("native:slope", "native:clip", "native:buffer"):
        assert name not in names and name in CATALOGS["qgis"]
