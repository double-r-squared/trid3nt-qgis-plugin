"""Lazy catalog declarations for independently selectable entries."""

TEMPLATES = (
    ("telemac_dye_release", "trid3nt.templates.telemac.dye_release.dye_release"),
    ("telemac_do_sag", "trid3nt.templates.telemac.do_sag.do_sag"),
    ("telemac_oil_spill", "trid3nt.templates.telemac.oil_spill.oil_spill"),
    ("telemac_bed_scour", "trid3nt.templates.telemac.bed_scour.bed_scour"),
    ("telemac_sediment_plume", "trid3nt.templates.telemac.sediment_plume.sediment_plume"),
    ("telemac_water_temperature", "trid3nt.templates.telemac.water_temperature.water_temperature"),
    ("telemac_micropollutant_release", "trid3nt.templates.telemac.micropollutant_release.micropollutant_release"),
    ("telemac_eutrophication", "trid3nt.templates.telemac.eutrophication.eutrophication"),
    ("telemac_ice_cover", "trid3nt.templates.telemac.ice_cover.ice_cover"),
    ("telemac_channel_dredging", "trid3nt.templates.telemac.channel_dredging.channel_dredging"),
    ("telemac_rain_on_grid", "trid3nt.templates.telemac.rain_on_grid.rain_on_grid"),
    ("telemac_rain_on_soil", "trid3nt.templates.telemac.rain_on_soil.rain_on_soil"),
    ("artemis_harbor_agitation", "trid3nt.templates.telemac.agitation.agitation"),
    ("tomawac_nearshore_waves", "trid3nt.templates.telemac.nearshore_waves.nearshore_waves"),
    ("tomawac_wave_driven_currents", "trid3nt.templates.telemac.wave_driven_currents.wave_driven_currents"),
    ("telemac3d_stratified_flow", "trid3nt.templates.telemac.stratified_flow.stratified_flow"),
    ("modflow_water_table", "trid3nt.templates.modflow.water_table.water_table"),
    ("modflow_plume", "trid3nt.templates.modflow.plume.plume"),
    ("geoclaw_tsunami_inundation", "trid3nt.templates.geoclaw.tsunami_inundation.tsunami_inundation"),
    ("geoclaw_storm_surge", "trid3nt.templates.geoclaw.storm_surge.storm_surge"),
    ("assimilate", "trid3nt.templates.pestpp.assimilate.assimilate"),
    ("calibrate", "trid3nt.templates.pestpp.calibrate.calibrate"),
    ("optimize", "trid3nt.templates.pestpp.optimize.optimize"),
    ("tradeoff", "trid3nt.templates.pestpp.tradeoff.tradeoff"),
    ("telemac2d", "trid3nt.templates.telemac.telemac2d.telemac2d"),
    ("telemac3d", "trid3nt.templates.telemac.telemac3d.telemac3d"),
    ("artemis", "trid3nt.templates.telemac.artemis.artemis"),
    ("tomawac", "trid3nt.templates.telemac.tomawac.tomawac"),
    ("mf6_gwf", "trid3nt.templates.modflow.mf6_gwf.mf6_gwf"),
    ("geoclaw", "trid3nt.templates.geoclaw.geoclaw.geoclaw"),
    ("pestpp", "trid3nt.templates.pestpp.pestpp.pestpp"),
    ("epanet", "trid3nt.templates.epanet.epanet.epanet"),
)

SCRIPT_TEMPLATES = ("telemac_rain_on_grid", "modflow_water_table")

LEGACY_SOURCES = (
    ("lookup_precip_return_period", "trid3nt.sources.climate.lookup_precip_return_period.lookup_precip_return_period"),
    ("geocode_location", "trid3nt.sources.socioeconomic.geocode_location.geocode_location"),
)

QGIS = (
    ("native:slope", "trid3nt.qgis"),
    ("native:clip", "trid3nt.qgis"),
    ("native:buffer", "trid3nt.qgis"),
)
