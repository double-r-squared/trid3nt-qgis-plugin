"""Catalog searches rank declared coverage without excluding misses."""

import pytest
import yaml

from trid3nt.sources.catalog import index, search


def _record(root, name, rings, data_class="terrain", geometry="polygon"):
    path = root / name / "record.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({
        "id": name, "geometry": geometry,
        "types": [{"data_class": data_class, "provenance": "measured",
                   "extent": {"kind": "surface" if rings else "service"},
                   "footprint": rings, "window": {"series": False}}],
        "access": {"source_class": name, "shape": "vector-fgb",
                   "endpoints": {"data": {"url": "https://example.com"}},
                   "output": {"layer_type": "vector", "ext": "fgb"},
                   "cache": {"ttl_class": "static-30d"},
                   "payload_estimate": {"model": "bbox_area", "mb_per_sq_deg": 1}},
    }))
    return path


def _box(west, east):
    return [[[west, 0], [east, 0], [east, 1], [west, 1]]]


def test_fraction_and_filters(tmp_path):
    root, cache = tmp_path / "rows", tmp_path / "cache"
    _record(root, "full", _box(0, 10))
    _record(root, "partial", _box(0, 3))
    _record(root, "miss", _box(20, 21))
    _record(root, "undisclosed", None)
    _record(root, "other_type", _box(0, 10), "hydrography")
    _record(root, "other_geometry", _box(0, 10), geometry="line")
    table = index(root=root, cache_dir=cache)
    rows = search((0, 0, 10, 1), "terrain", "polygon", table=table)
    by_id = {row["id"]: row for row in rows}
    assert by_id["full"]["fraction"] is None
    assert by_id["partial"]["fraction"] is None
    assert by_id["miss"]["fraction"] == 0
    assert by_id["undisclosed"]["fraction"] is None
    assert [row["id"] for row in search((0, 0, 10, 1), "hydrography", table=table)] == ["other_type"]


def test_changed_source_rebuilds_index(tmp_path):
    root, cache = tmp_path / "rows", tmp_path / "cache"
    path = _record(root, "changing", _box(0, 3))
    first = index(root=root, cache_dir=cache)
    assert search((0, 0, 10, 1), "terrain", table=first)[0]["fraction"] is None
    _record(root, "changing", _box(0, 10))
    second = index(root=root, cache_dir=cache)
    assert first != second
    assert path.exists()
    assert search((0, 0, 10, 1), "terrain", table=second)[0]["fraction"] is None


def test_index_uses_declaration_loader(monkeypatch, tmp_path):
    from trid3nt.sources import catalog
    calls = []
    monkeypatch.setattr(catalog, "declared_specs", lambda: calls.append(True) or {})
    catalog.index(cache_dir=tmp_path)
    assert calls == [True]


def test_spatial_install_failure_is_typed(monkeypatch):
    import duckdb
    from trid3nt.sources import catalog
    from trid3nt.errors import DeclarativeError
    class Connection:
        def execute(self, statement):
            raise duckdb.Error("unavailable")
        def close(self):
            pass
    monkeypatch.setattr(catalog.duckdb, "connect", lambda: Connection())
    with pytest.raises(DeclarativeError) as caught:
        catalog._connection()
    assert caught.value.error_code == "DUCKDB_SPATIAL_UNAVAILABLE"


def test_default_index_rebuilds_when_loaded_record_changes(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from trid3nt.sources import catalog
    from trid3nt_contracts.coverage import Coverage, CoverageExtent, CoverageWindow
    def spec(east):
        row = Coverage(data_class="terrain", kind="measured", extent=CoverageExtent(
            kind="surface", rings=[[(0, 0), (east, 0), (east, 1), (0, 1)]]),
            window=CoverageWindow(series=False))
        return SimpleNamespace(output=SimpleNamespace(layer_type="raster", style={}), coverage=[row])
    loaded = {"source": spec(3)}
    monkeypatch.setattr(catalog, "declared_specs", lambda: loaded)
    first = catalog.index(cache_dir=tmp_path)
    loaded["source"] = spec(10)
    second = catalog.index(cache_dir=tmp_path)
    assert first != second
    assert catalog.search((0, 0, 10, 1), "terrain", table=second)[0]["fraction"] is None


def test_item_query_union_and_failure(tmp_path, monkeypatch):
    from trid3nt.sources import catalog
    root, cache = tmp_path / 'rows', tmp_path / 'cache'
    path = _record(root, 'items', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data'}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=cache)
    monkeypatch.setattr(catalog, '_query_items', lambda spec, aoi: (
        [__import__('shapely').geometry.box(0, 0, 2, 1),
         __import__('shapely').geometry.box(1, 0, 3, 1)], None, []))
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] == pytest.approx(.3, abs=1e-5)
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, '_query_items', lambda spec, aoi: (_ for _ in ()).throw(RuntimeError('upstream broke')))
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] is None
    assert 'upstream broke' in row['coverage_error']


def test_arcgis_query_uses_published_polygons_and_reports_errors(tmp_path, monkeypatch):
    import requests
    from trid3nt.sources import catalog
    root = tmp_path / 'rows'
    path = _record(root, 'query_row', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data'}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {'type': 'FeatureCollection', 'features': [
                {'geometry': {'type': 'Polygon', 'coordinates': [[[0, 0], [3, 0], [3, 1], [0, 1], [0, 0]]]}, 'properties': {}}]}
    monkeypatch.setattr(requests, 'get', lambda *args, **kwargs: Response())
    catalog._item_cache.clear()
    assert search((0, 0, 10, 1), 'terrain', table=table)[0]['fraction'] == pytest.approx(.3, abs=1e-5)
    catalog._item_cache.clear()
    monkeypatch.setattr(requests, 'get', lambda *args, **kwargs: (_ for _ in ()).throw(requests.Timeout('upstream timeout')))
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] is None
    assert row['coverage_error'] == 'upstream timeout'


def test_item_query_empty_is_zero(tmp_path, monkeypatch):
    from trid3nt.sources import catalog
    root = tmp_path / 'rows'
    path = _record(root, 'empty', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data'}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, '_query_items', lambda spec, bounds: ([], [], []))
    assert search((0, 0, 10, 1), 'terrain', table=table)[0]['fraction'] == 0


def test_stac_query_paginates_and_keeps_item_dates(tmp_path, monkeypatch):
    import requests
    from trid3nt.sources import catalog
    root = tmp_path / 'rows'
    path = _record(root, 'stac_items', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data', 'format': 'stac', 'collections': ['terrain']}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    pages = [
        {'type': 'FeatureCollection', 'features': [{'geometry': {'type': 'Polygon', 'coordinates': [[[0, 0], [2, 0], [2, 1], [0, 1], [0, 0]]]}, 'properties': {'datetime': '2021-01-01T00:00:00Z'}}], 'links': [{'rel': 'next', 'href': 'https://example.com/next'}]},
        {'type': 'FeatureCollection', 'features': [{'geometry': {'type': 'Polygon', 'coordinates': [[[1, 0], [3, 0], [3, 1], [1, 1], [1, 0]]]}, 'properties': {'datetime': '2022-01-01T00:00:00Z'}}], 'links': []},
    ]
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return pages.pop(0)
    monkeypatch.setattr(requests, 'get', lambda *args, **kwargs: Response())
    catalog._item_cache.clear()
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] == pytest.approx(.3, abs=1e-5)
    assert row['latest'] == '2022-01-01T00:00:00Z'


def test_item_results_are_cached_by_source_and_bbox(tmp_path, monkeypatch):
    from shapely.geometry import box
    from trid3nt.sources import catalog
    root = tmp_path / 'rows'
    path = _record(root, 'cached_items', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data'}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    calls = []
    def query(spec, bounds):
        calls.append(bounds)
        return [box(0, 0, 3, 1)], [], []
    catalog._item_cache.clear()
    monkeypatch.setattr(catalog, '_query_items', query)
    search((0, 0, 10, 1), 'terrain', table=table)
    search((0, 0, 10, 1), 'terrain', table=table)
    search((0, 0, 9, 1), 'terrain', table=table)
    assert len(calls) == 2


def test_manifest_items_join_by_record_id(tmp_path, monkeypatch):
    import requests
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("unexpected network")))
    import geopandas as gpd
    from shapely.geometry import box
    root, cache = tmp_path / 'rows', tmp_path / 'index'
    for name in ('tiles_a', 'tiles_b'):
        path = _record(root, name, _box(0, 10))
        record = yaml.safe_load(path.read_text())
        record['items'] = {'kind': 'manifest', 'endpoint': 'data'}
        path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=cache)
    gpd.GeoDataFrame({'id': ['tiles_a', 'tiles_b'], 'footprint': [box(0, 0, 3, 1), box(0, 0, 8, 1)]}, geometry='footprint', crs='EPSG:4326').to_parquet(cache / 'items.parquet', index=False)
    rows = {row['id']: row for row in search((0, 0, 10, 1), 'terrain', table=table)}
    assert rows['tiles_a']['fraction'] == pytest.approx(.3, abs=1e-5)
    assert rows['tiles_b']['fraction'] == pytest.approx(.8, abs=1e-5)


def test_cudem_harvest_writes_published_tiles_and_preserves_other_sources(tmp_path, monkeypatch):
    import geopandas as gpd
    from shapely.geometry import box
    from scripts import harvest_cudem_items as harvest
    gpd.GeoDataFrame({'id': ['other'], 'footprint': [box(0, 0, 1, 1)]}, geometry='footprint', crs='EPSG:4326').to_parquet(tmp_path / 'items.parquet', index=False)
    monkeypatch.setattr(harvest, '_manifest_urls', lambda timeout: ['https://example.com/ncei19_n39x00_w075x25_2014v1.tif'])
    path, count = harvest.harvest(tmp_path)
    frame = gpd.read_parquet(path)
    assert count == 1
    assert set(frame['id']) == {'other', 'fetch_cudem'}
    assert frame[frame['id'] == 'fetch_cudem'].geometry.iloc[0].bounds == (-75.25, 38.75, -75.0, 39.0)


def test_missing_manifest_is_undisclosed(tmp_path):
    root = tmp_path / 'rows'
    path = _record(root, 'manifest_missing', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'manifest', 'endpoint': 'data'}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] is None
    assert 'item manifest missing' in row['coverage_error']


def test_tnm_query_pages_bbox_items_and_dates(tmp_path, monkeypatch):
    import requests
    from trid3nt.sources import catalog
    root = tmp_path / 'rows'
    path = _record(root, 'tnm_items', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data', 'format': 'tnm', 'dataset': 'example', 'datetime_field': 'publicationDate'}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    pages = [
        {'total': 2, 'items': [{'boundingBox': {'minX': 0, 'minY': 0, 'maxX': 2, 'maxY': 1}, 'publicationDate': '2021-01-01'}]},
        {'total': 2, 'items': [{'boundingBox': {'minX': 1, 'minY': 0, 'maxX': 3, 'maxY': 1}, 'publicationDate': '2022-01-01'}]},
    ]
    calls = []
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return pages.pop(0)
    def get(url, *, params, timeout):
        calls.append((url, params))
        return Response()
    monkeypatch.setattr(requests, 'get', get)
    catalog._item_cache.clear()
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] == pytest.approx(.3, abs=1e-5)
    assert row['latest'] == '2022-01-01'
    assert [params['offset'] for _, params in calls] == [0, 1]
    assert calls[0][1]['datasets'] == 'example'


def test_tnm_bad_bbox_is_undisclosed(tmp_path, monkeypatch):
    import requests
    from trid3nt.sources import catalog
    root = tmp_path / 'rows'
    path = _record(root, 'bad_tnm', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data', 'format': 'tnm', 'dataset': 'example'}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {'total': 1, 'items': [{'boundingBox': {'minX': 3, 'minY': 0, 'maxX': 1, 'maxY': 1}}]}
    monkeypatch.setattr(requests, 'get', lambda *args, **kwargs: Response())
    catalog._item_cache.clear()
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] is None
    assert 'invalid bounding box' in row['coverage_error']


def test_3dep_item_query_matches_reader_dataset():
    from trid3nt.sources._router.spec import load_spec_from_path
    from pathlib import Path
    spec = load_spec_from_path(Path('trid3nt/sources/terrain/fetch_3dep_extra/record.yaml'))
    assert spec.items.dataset == 'National Elevation Dataset (NED) 1 arc-second Current'


def test_nhd_feature_records_have_no_item_query():
    from pathlib import Path
    from trid3nt.sources._router.spec import load_spec_from_path
    for name in ('fetch_nhd_hr_river_areas', 'fetch_nhd_hr_waterbodies'):
        spec = load_spec_from_path(Path('trid3nt/sources/hydrology') / name / 'record.yaml')
        assert spec.items is None


def test_imageserver_item_footprints_use_export_filter_and_preserve_holes(tmp_path, monkeypatch):
    import requests
    from trid3nt.sources import catalog
    root = tmp_path / 'rows'
    path = _record(root, 'image_items', _box(0, 10))
    record = yaml.safe_load(path.read_text())
    record['items'] = {'kind': 'query', 'endpoint': 'data', 'format': 'arcgis-image'}
    record['access']['ingest'] = {'access': 'imageserver_export', 'imageserver': {'service': 'DEM_all', 'export_query': {'mosaicRule': '{"where":"Name=\'published\'"}'}}}
    path.write_text(yaml.safe_dump(record))
    table = index(root=root, cache_dir=tmp_path / 'index')
    calls = []
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {'features': [{'geometry': {'rings': [
                [[0, 0], [0, 1], [3, 1], [3, 0], [0, 0]],
                [[1, .25], [2, .25], [2, .75], [1, .75], [1, .25]]]}, 'attributes': {}}]}
    def get(url, *, params, timeout):
        calls.append((url, params))
        return Response()
    monkeypatch.setattr(requests, 'get', get)
    catalog._item_cache.clear()
    row = search((0, 0, 10, 1), 'terrain', table=table)[0]
    assert row['fraction'] == pytest.approx(.25, abs=1e-4)
    assert calls[0][0].endswith('/DEM_all/ImageServer/query')
    assert calls[0][1]['where'] == "Name='published'"


def test_published_bathymetry_items_are_declared():
    from pathlib import Path
    from trid3nt.sources._router.spec import load_spec_from_path
    for name in ('fetch_ncei_tsunami_dem', 'fetch_greatlakes_bathymetry', 'fetch_regional_coastal_dem'):
        spec = load_spec_from_path(Path('trid3nt/sources/ocean') / name / 'record.yaml')
        assert spec.items is not None and spec.items.kind == 'query'


def test_fetch_dem_items_are_the_third_arc_second_product():
    from pathlib import Path
    from trid3nt.sources._router.spec import load_spec_from_path
    spec = load_spec_from_path(Path('trid3nt/sources/terrain/fetch_dem/record.yaml'))
    assert spec.items.format == 'tnm'
    assert spec.items.dataset == 'National Elevation Dataset (NED) 1/3 arc-second Current'
    assert spec.endpoints[spec.items.endpoint].url == 'https://tnmaccess.nationalmap.gov/'


def test_fetch_dem_ranks_above_fetch_3dep_extra_when_both_items_cover(monkeypatch):
    import requests
    from trid3nt.runtime.match import Need, ranked_choice
    from trid3nt.sources import catalog
    from trid3nt.sources._router.registration import get_spec
    specs = {name: get_spec(name) for name in ('fetch_dem', 'fetch_3dep_extra')}
    monkeypatch.setattr(catalog, 'declared_specs', lambda: specs)
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {'total': 1, 'items': [{'boundingBox': {'minX': -95, 'minY': 41, 'maxX': -93, 'maxY': 43}}]}
    monkeypatch.setattr(requests, 'get', lambda url, *, params, timeout: Response())
    catalog._item_cache.clear()
    rows = [(name, row) for name, spec in specs.items() for row in spec.coverage]
    need = Need(slot='ground', data_class='terrain', aoi=(-93.6729, 41.6625, -93.6369, 41.6895), mesh_m=20)
    choice, names = ranked_choice(need, rows)
    assert names[0] == 'fetch_dem'
    assert choice.picked == 'fetch_dem'
