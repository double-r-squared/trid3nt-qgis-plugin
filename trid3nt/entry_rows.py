"""Lazy catalog declarations for independently selectable entries."""

from pathlib import Path

#: A template that is one yaml document: ``templates/<engine>/<name>.yaml``, named by its file stem.
_FILES = tuple(sorted((Path(__file__).parent / "templates").glob("*/*.yaml")))
FILE_TEMPLATES = {path.stem: path for path in _FILES if path.parent.name != "meshes"}
MESH_TEMPLATES = {path.stem: path for path in _FILES if path.parent.name == "meshes"}

#: An operation of ours: ``routines/<name>.py``, named by its file stem, which registers it with ``register_entry``.
ROUTINES = tuple(path.stem for path in sorted((Path(__file__).parent / "routines").glob("[a-z]*.py")))

#: An entry an engine declares with no yaml template (a bare model or a stage), by name: the engine module whose
#: ``DECLARED`` table holds it, beside the ``entries.yaml`` that carries its search text.
DECLARED = {
    "telemac2d": "trid3nt.engines.telemac.bare",
    "telemac3d": "trid3nt.engines.telemac.bare",
    "artemis": "trid3nt.engines.telemac.bare",
    "tomawac": "trid3nt.engines.telemac.bare",
    "mf6_gwf": "trid3nt.engines.modflow.bare",
    "geoclaw": "trid3nt.engines.geoclaw.bare",
    "openquake": "trid3nt.engines.openquake.bare",
    "epanet": "trid3nt.engines.epanet.bare",
    "swmm": "trid3nt.engines.swmm.bare",
    "mascaret": "trid3nt.engines.mascaret.bare",
    "pestpp": "trid3nt.engines.pestpp.bare",
    "assimilate": "trid3nt.engines.pestpp.bare",
    "calibrate": "trid3nt.engines.pestpp.bare",
    "optimize": "trid3nt.engines.pestpp.bare",
    "tradeoff": "trid3nt.engines.pestpp.bare",
}

LEGACY_SOURCES = (
    ("lookup_precip_return_period", "trid3nt.sources.climate.lookup_precip_return_period.lookup_precip_return_period"),
    ("geocode_location", "trid3nt.sources.socioeconomic.geocode_location.geocode_location"),
)
