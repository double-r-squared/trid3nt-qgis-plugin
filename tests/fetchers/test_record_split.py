"""Each independently published dataset has its own source record."""
from pathlib import Path
import importlib.util
import pytest
from trid3nt.sources.declared import source_rows
from trid3nt.entries import CATALOGS
from trid3nt.sources._router.spec import load_spec_from_path

FAMILIES = {
    'epa_frs_facilities': 'tri water hazwaste air brownfields superfund',
    'hifld_critical_infrastructure': 'hospitals schools fire_stations police power_plants',
    'usace_levees': 'leveed_areas system_routes embankments',
    'usgs_model_k': 'jbcc des_moines',
    'usgs_model_layers': 'jbcc des_moines',
    'usgs_model_thickness': 'jbcc des_moines',
    'usgs_model_water_table': 'jbcc des_moines',
    'administrative_boundaries': 'state county place cdp zcta',
    'storm_tracks': 'ibtracs nhc_current',
}

@pytest.mark.parametrize('family', FAMILIES)
def test_split_records_are_loadable_and_old_record_removed(family):
    rows = source_rows()
    assert 'fetch_' + family not in rows
    for suffix in FAMILIES[family].split():
        name = 'fetch_' + family + '_' + suffix
        assert name in rows
        spec = load_spec_from_path(rows[name])
        assert spec.name == name
        assert spec.corpus
        assert name in CATALOGS["source"]


def test_service_description_drift():
    path = Path('scripts/check_records.py')
    spec = importlib.util.spec_from_file_location('check_records', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fake = {'id': 4, 'name': 'Flood zones', 'geometryType': 'esriGeometryPolygon',
            'extent': {'xmin': 1, 'ymin': 2, 'xmax': 3, 'ymax': 4,
                       'spatialReference': {'wkid': 4326}}}
    expected = module.structural_block(fake)
    assert module.diff_structure(expected, fake) == []
    assert module.diff_structure(expected, dict(fake, name='Different'))
