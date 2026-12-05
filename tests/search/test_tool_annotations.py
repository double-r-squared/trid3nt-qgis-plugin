"""The session tool registry remains populated."""

from trid3nt.tools import get_registered_tools


def test_session_tool_registry_has_fourteen_entries():
    assert len(get_registered_tools()) == 14


def test_processing_entries_are_separate_from_the_tool_registry():
    from trid3nt.entries import CATALOGS

    names = {entry.metadata.name for entry in get_registered_tools()}
    assert {"run_qgis_algorithm", "run_pyqgis"}.isdisjoint(names)
    for name in ("native:slope", "native:clip", "native:buffer"):
        assert name not in names and name in CATALOGS["qgis"]
