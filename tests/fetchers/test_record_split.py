"""Each independently published dataset has its own source record."""
from pathlib import Path
import importlib.util
import pytest
from trid3nt.sources.declared import source_rows
from trid3nt.entries import CATALOGS
from trid3nt.sources._router.spec import load_spec_from_path

FAMILIES = {
    'epa.frs_facilities': 'toxic_releases water_dischargers hazardous_waste air_emissions brownfields superfund',
    'hifld': 'hospitals public_schools fire_stations local_law_enforcement_locations power_plants',
    'usace.nld': 'leveed_areas system_routes embankments',
    'usgs.jbcc_mf6': 'k layers thickness water_table',
    'usgs.des_moines_mf6': 'k layers thickness water_table head_targets',
    'census.tigerweb': 'states counties incorporated_places census_designated_places zcta',
    'noaa': 'ncei.ibtracs nhc.current_storms',
}

@pytest.mark.parametrize('family', FAMILIES)
def test_split_records_are_loadable(family):
    rows = source_rows()
    for suffix in FAMILIES[family].split():
        name = family + '.' + suffix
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
