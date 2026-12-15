"""Shared checks for source coverage declarations."""

from __future__ import annotations

import pathlib

import pytest


@pytest.fixture(scope="session")
def class_routes_to_the_match():
    from trid3nt.runtime.match import sources_with_coverage

    def check(data_class: str, fetcher: str) -> None:
        assert any(name == fetcher and row.data_class == data_class
                   for name, row in sources_with_coverage())
    return check


_GRIDS = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "proj_grids"


@pytest.fixture
def proj_grids(monkeypatch):
    """Point PROJ at one excerpt directory of real grids ("capecod" or "alaska") for a test.

    The installed-grid directory is pointed at an absent path, so a test reads only the excerpt."""
    import pyproj

    original = pyproj.datadir.get_data_dir()

    def use(place: str) -> None:
        pyproj.datadir.set_data_dir(original)
        pyproj.datadir.append_data_dir(str(_GRIDS / place))

    monkeypatch.setenv("TRID3NT_PROJ_GRIDS", str(_GRIDS / "absent"))
    yield use
    pyproj.datadir.set_data_dir(original)
