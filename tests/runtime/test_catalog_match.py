"""Source matching ranks coverage fraction first."""
from trid3nt_contracts.coverage import Coverage, CoverageExtent, CoverageWindow
from trid3nt.runtime.match import Need, ranked_choice


def _surface(west, east, resolution):
    return Coverage(data_class="terrain", kind="measured",
                    extent=CoverageExtent(kind="surface", rings=[[(west, 0), (east, 0), (east, 1), (west, 1)]]),
                    window=CoverageWindow(series=False), resolution_m=resolution)


def test_fraction_precedes_resolution_and_misses_are_excluded():
    need = Need(slot="ground", data_class="terrain", aoi=(0, 0, 10, 1), lon=5, lat=.5)
    rows = [("miss", _surface(20, 21, 1)), ("partial", _surface(0, 3, 1)), ("full", _surface(0, 10, 100))]
    choice, names = ranked_choice(need, rows)
    assert names == ("full", "partial")
    assert choice.picked == "full"
    assert next(row for row in choice.rows if row.fetcher == "miss").excluded.startswith("does not reach this place")


def test_default_candidates_use_the_index(monkeypatch):
    import trid3nt.runtime.match as matching
    from trid3nt.sources import catalog
    rows = [("partial", _surface(0, 3, 1)), ("full", _surface(0, 10, 100))]
    monkeypatch.setattr(matching, "sources_with_coverage", lambda: rows)
    seen = []
    def search(aoi, data_type, **kwargs):
        seen.append((aoi, data_type, kwargs))
        return [{"id": "full", "entry_key": catalog.entry_key(rows[1][1]), "fraction": 1.0},
                {"id": "partial", "entry_key": catalog.entry_key(rows[0][1]), "fraction": .3}]
    monkeypatch.setattr(catalog, "search", search)
    choice, names = matching.ranked_choice(Need(slot="ground", data_class="terrain", aoi=(0, 0, 10, 1)))
    assert names == ("full", "partial")
    assert choice.picked == "full"
    assert seen == [((0, 0, 10, 1), "terrain", {})]


def test_index_rows_join_by_entry_not_position(monkeypatch):
    import trid3nt.runtime.match as matching
    from trid3nt.sources import catalog
    partial, full = _surface(0, 3, 1), _surface(0, 10, 100)
    rows = [("same", partial), ("same", full)]
    monkeypatch.setattr(matching, "sources_with_coverage", lambda: rows)
    def search(aoi, data_type, **kwargs):
        return [{"id": "same", "entry_key": catalog.entry_key(full), "fraction": 1.0},
                {"id": "same", "entry_key": catalog.entry_key(partial), "fraction": .3}]
    monkeypatch.setattr(catalog, "search", search)
    choice, _ = matching.ranked_choice(Need(slot="ground", data_class="terrain", aoi=(0, 0, 10, 1)))
    assert choice.rows[0].resolution == "100 m"


def test_item_failure_ranks_undisclosed_after_measured_fraction(monkeypatch):
    from trid3nt.sources import catalog
    measured, unknown = _surface(0, 10, 100), _surface(0, 10, 1)
    rows = [('unknown', unknown), ('measured', measured)]
    monkeypatch.setattr(catalog, 'search', lambda *args, **kwargs: [
        {'id': 'unknown', 'entry_key': catalog.entry_key(unknown), 'fraction': None, 'coverage_error': 'upstream timeout'},
        {'id': 'measured', 'entry_key': catalog.entry_key(measured), 'fraction': .2}])
    _, names = ranked_choice(Need(slot='ground', data_class='terrain', aoi=(0, 0, 10, 1)), rows)
    assert names == ('measured', 'unknown')


def test_item_recency_breaks_otherwise_equal_rank(monkeypatch):
    from trid3nt.sources import catalog
    older, newer = _surface(0, 10, 10), _surface(0, 10, 10)
    rows = [('older', older), ('newer', newer)]
    monkeypatch.setattr(catalog, 'search', lambda *args, **kwargs: [
        {'id': 'older', 'entry_key': catalog.entry_key(older), 'fraction': 1, 'latest': '2021-01-01T00:00:00Z'},
        {'id': 'newer', 'entry_key': catalog.entry_key(newer), 'fraction': 1, 'latest': '2022-01-01T00:00:00Z'}])
    _, names = ranked_choice(Need(slot='ground', data_class='terrain', aoi=(0, 0, 10, 1)), rows)
    assert names == ('newer', 'older')


def test_empty_item_result_is_excluded(monkeypatch):
    from trid3nt.sources import catalog
    coverage = _surface(0, 10, 1)
    monkeypatch.setattr(catalog, 'search', lambda *args, **kwargs: [
        {'id': 'empty', 'entry_key': catalog.entry_key(coverage), 'fraction': 0}])
    choice, names = ranked_choice(Need(slot='ground', data_class='terrain', aoi=(0, 0, 10, 1)), [('empty', coverage)])
    assert not names
    assert choice.rows[0].excluded.startswith('does not reach this place')
