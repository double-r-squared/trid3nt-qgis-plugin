"""Catalog searches rank declared coverage without excluding misses."""

import pytest
import yaml

from trid3nt.sources.catalog import index, search


def _record(root, name, rings, data_class="terrain", geometry="polygon"):
    path = root.joinpath(*name.split("."), "record.yaml")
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
    spec = load_spec_from_path(Path('trid3nt/sources/usgs/three_dep/resolution_tiers/record.yaml'))
    assert spec.items.dataset == 'National Elevation Dataset (NED) 1 arc-second Current'


def test_nhd_feature_records_have_no_item_query():
    from pathlib import Path
    from trid3nt.sources._router.spec import load_spec_from_path
    for name in ('usgs.nhdplus_hr.nhdarea.features', 'usgs.nhdplus_hr.nhdwaterbody.features'):
        spec = load_spec_from_path(Path('trid3nt/sources').joinpath(*name.split('.'), 'record.yaml'))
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
    for name in ('noaa.ncei.tsunami_inundation_dem', 'noaa.ncei.great_lakes_bathymetry', 'noaa.ncei.regional_coastal_dem'):
        spec = load_spec_from_path(Path('trid3nt/sources').joinpath(*name.split('.'), 'record.yaml'))
        assert spec.items is not None and spec.items.kind == 'query'


def test_fetch_dem_items_are_the_third_arc_second_product():
    from pathlib import Path
    from trid3nt.sources._router.spec import load_spec_from_path
    spec = load_spec_from_path(Path('trid3nt/sources/usgs/three_dep/one_3_arcsec/record.yaml'))
    assert spec.items.format == 'tnm'
    assert spec.items.dataset == 'National Elevation Dataset (NED) 1/3 arc-second Current'
    assert spec.endpoints[spec.items.endpoint].url == 'https://tnmaccess.nationalmap.gov/'


def test_fetch_dem_ranks_above_fetch_3dep_extra_when_both_items_cover(monkeypatch):
    import requests
    from trid3nt.runtime.match import Need, ranked_choice
    from trid3nt.sources import catalog
    from trid3nt.sources._router.registration import get_spec
    specs = {name: get_spec(name) for name in ('usgs.three_dep.one_3_arcsec', 'usgs.three_dep.resolution_tiers')}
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
    assert names[0] == 'usgs.three_dep.one_3_arcsec'
    assert choice.picked == 'usgs.three_dep.one_3_arcsec'


def _urllist_response(monkeypatch, text):
    import requests

    class Response:
        def raise_for_status(self):
            pass

    Response.text = text
    monkeypatch.setattr(requests, 'get', lambda *a, **k: Response())


def test_a_tile_list_names_each_tile_by_the_corner_its_filename_states(monkeypatch):
    from trid3nt.sources import catalog
    from trid3nt.sources._router.registration import get_spec
    base = 'https://x/dem/'
    names = ['ncei19_n30X00_w085X50_2019v1.tif', 'ncei19_n39x00_w075x25_2014v1.tif', 'ncei19_s10X50_e150X25_2020v1.tiff']
    _urllist_response(monkeypatch, '\n'.join([base + n for n in names] + ['', base + 'readme.txt']))
    spec = get_spec('noaa.ncei.cudem.one_9_arcsec')
    geometries, dates, links, raw = catalog._query_items(spec, (-85.45, 29.80, -85.30, 29.95))
    assert [g.bounds for g in geometries] == [(-85.5, 29.75, -85.25, 30.0)] and dates == []
    assert links == [base + names[0]] and raw == [{'url': base + names[0]}]
    south_east = catalog._query_items(spec, (150.3, -10.7, 150.4, -10.6))
    assert [g.bounds for g in south_east[0]] == [(150.25, -10.75, 150.5, -10.5)]


def test_a_tile_list_line_that_names_no_corner_refuses_rather_than_dropping_the_tile(monkeypatch):
    from trid3nt.sources import catalog
    from trid3nt.sources._router.registration import get_spec
    _urllist_response(monkeypatch, 'https://x/dem/ncei19_n30X00_w085X50_2019v1.tif\nhttps://x/dem/unnamed.tif')
    with pytest.raises(ValueError, match='unnamed.tif'):
        catalog._query_items(get_spec('noaa.ncei.cudem.one_9_arcsec'), (-85.45, 29.80, -85.30, 29.95))
    _urllist_response(monkeypatch, 'notes only')
    with pytest.raises(ValueError, match='no raster URL'):
        catalog._query_items(get_spec('noaa.ncei.cudem.one_9_arcsec'), (-85.45, 29.80, -85.30, 29.95))


def _scheme(tmp_path, monkeypatch, keys, truncated='false'):
    """A listing that answers ``keys`` and a GeoPackage of three tiles - fine, coarse, undelivered - read where the newest key says."""
    import geopandas as gpd
    import requests
    from shapely.geometry import box
    from trid3nt.sources import catalog

    frame = gpd.GeoDataFrame(
        {'tile': ['FINE', 'COARSE', 'UNDELIVERED'],
         'GeoTIFF_Link': ['https://x/FINE.tiff', 'https://x/COARSE.tiff', None],
         'Resolution': ['4m', '16m', None],
         'geometry': [box(-85.6, 30.0, -85.5, 30.1), box(-85.5, 30.0, -85.4, 30.1), box(-85.4, 30.0, -85.3, 30.1)]},
        crs='EPSG:4326')
    path = tmp_path / 'scheme.gpkg'
    frame.to_file(path, driver='GPKG')
    body = ''.join(f'<Contents><Key>{key}</Key></Contents>' for key in keys)
    listing = (f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>{truncated}</IsTruncated>'
               f'{body}</ListBucketResult>').encode()
    asked, read = [], []

    class Response:
        content = listing

        def raise_for_status(self):
            pass

    monkeypatch.setattr(requests, 'get', lambda url, **k: asked.append((url, k['params'])) or Response())
    real = gpd.read_file
    monkeypatch.setattr(catalog.gpd, 'read_file', lambda target, **k: read.append(target) or real(path, **k))
    return asked, read


def test_the_newest_scheme_geopackage_is_read_and_a_tile_defined_but_not_delivered_is_not_data(tmp_path, monkeypatch):
    from trid3nt.sources import catalog
    from trid3nt.sources._router.registration import get_spec
    prefix = 'BlueTopo/_BlueTopo_Tile_Scheme/'
    asked, read = _scheme(tmp_path, monkeypatch, [prefix + 'Scheme_20260101_000000.gpkg', prefix + 'Scheme_20261207_111654.gpkg', prefix + 'notes.txt'])
    geometries, dates, links, raw = catalog._query_items(get_spec('noaa.ocs.bluetopo'), (-85.6, 30.0, -85.3, 30.1))
    assert asked == [('https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com/', {'list-type': '2', 'prefix': prefix})]
    assert read == ['/vsicurl/https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com/' + prefix + 'Scheme_20261207_111654.gpkg']
    assert sorted(links) == ['https://x/COARSE.tiff', 'https://x/FINE.tiff'] and dates == []
    assert all('geometry' not in item for item in raw) and {item['tile'] for item in raw} == {'FINE', 'COARSE'}
    assert len(geometries) == 2


def test_a_scheme_listing_with_no_geopackage_or_cut_short_refuses(tmp_path, monkeypatch):
    from trid3nt.sources import catalog
    from trid3nt.sources._router.registration import get_spec
    _scheme(tmp_path, monkeypatch, ['BlueTopo/_BlueTopo_Tile_Scheme/notes.txt'])
    with pytest.raises(ValueError, match='no GeoPackage'):
        catalog._query_items(get_spec('noaa.ocs.bluetopo'), (-85.6, 30.0, -85.3, 30.1))
    _scheme(tmp_path, monkeypatch, ['BlueTopo/_BlueTopo_Tile_Scheme/a.gpkg'], truncated='true')
    with pytest.raises(ValueError, match='truncated'):
        catalog._query_items(get_spec('noaa.ocs.bluetopo'), (-85.6, 30.0, -85.3, 30.1))


@pytest.mark.parametrize("spacing,expected,shown", [
    (["4m"], "noaa.ncei.cudem.one_9_arcsec", "4 m"),
    (["4m", "2m"], "noaa.ocs.bluetopo", "2 m"),
    (["unknown"], "noaa.ocs.bluetopo", "2 m"),
])
def test_bed_ranks_the_native_cell_of_intersecting_tiles(monkeypatch, spacing, expected, shown):
    """Synthetic item responses at the Copalis coast."""
    from shapely.geometry import box
    from trid3nt.runtime.match import Need, match, sources_with_coverage
    from trid3nt.sources import catalog

    def items(spec, bounds):
        raw = [{"Resolution": cell} for cell in spacing] if spec.items.resolution_m_field else [{}]
        return [box(*bounds)] * len(raw), [], ["tile"] * len(raw), raw

    monkeypatch.setattr(catalog, "cached_items", items)
    rows = [(name, row) for name, row in sources_with_coverage()
            if name in {"noaa.ocs.bluetopo", "noaa.ncei.cudem.one_9_arcsec"}]
    choice = match(Need("bed", "bathymetry", aoi=(-124.195, 47.11, -124.155, 47.145),
                        mesh_m=111320 * 4 / 30, frame="NAVD88"), rows)
    assert choice.picked == expected
    assert next(row.resolution for row in choice.rows if row.fetcher == "noaa.ocs.bluetopo") == shown


def test_scheme_listing_follows_the_continuation_token(tmp_path, monkeypatch):
    import requests
    from types import SimpleNamespace
    from trid3nt.sources import catalog
    from trid3nt.sources._router.registration import get_spec

    _, read = _scheme(tmp_path, monkeypatch, ['a.gpkg'])
    pages = [b'<ListBucketResult><IsTruncated>true</IsTruncated><NextContinuationToken>more</NextContinuationToken>'
             b'<Contents><Key>a.gpkg</Key></Contents></ListBucketResult>',
             b'<ListBucketResult><Contents><Key>z.gpkg</Key></Contents></ListBucketResult>']

    def get(url, params, timeout):
        assert params.get("continuation-token") == (None if len(pages) == 2 else "more")
        return SimpleNamespace(content=pages.pop(0), raise_for_status=lambda: None)

    monkeypatch.setattr(requests, "get", get)
    catalog._query_items(get_spec("noaa.ocs.bluetopo"), (-85.6, 30.0, -85.3, 30.1))
    assert read[0].endswith("/z.gpkg")
