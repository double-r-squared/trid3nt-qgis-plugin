from trid3nt.engines.telemac.bare import CHANNEL_MESH
from trid3nt.engines.telemac.modules import series
from trid3nt.engines.telemac.modules.telemac2d import (
    Infiltration, LANDCOVER_CN_MANNING, LANDCOVER_UNMAPPED, Rating, Storm,
)


if "c" in globals():
    m = c.telemac2d()
    m.domain = find(data_class="hydrography", kind="basin", at="pour_point", span_km=15.0)
    m.bed = find(data_class="terrain").steps("merge_surfaces", "interpolate_surface")
    m.rivers = find(data_class="hydrography", geometry="polyline")
    m.landcover = find(data_class="land cover")
    m.rain = find(data_class="precipitation series").optional_find()
    m.steep_slope_correction = False
    m.mesh_max_edge_m = 300.0
    m.mesh_recipe = CHANNEL_MESH

    m.GEOMETRY_FILE = "rog.slf"
    m.BOUNDARY_CONDITIONS_FILE = "rog.cli"
    m.RESULTS_FILE = "r2d_rog.slf"
    # in solver steps, not seconds
    m.GRAPHIC_PRINTOUT_PERIOD = 900
    m.LISTING_PRINTOUT_PERIOD = 900
    m.DURATION = 43200.0
    m.TYPE_OF_ADVECTION = [1, 5]
    m.SUPG_OPTION = [0, 0]
    m.MASS_LUMPING_ON_H = 1.0
    m.CONTINUITY_CORRECTION = True
    m.SOLVER = 1
    m.SOLVER_ACCURACY = 1.0e-6
    m.MAXIMUM_NUMBER_OF_ITERATIONS_FOR_SOLVER = 200
    m.IMPLICITATION_FOR_DEPTH = 0.6
    m.IMPLICITATION_FOR_VELOCITY = 0.6
    # an overland sheet's surface follows the ground
    m.FREE_SURFACE_GRADIENT_COMPATIBILITY = 0.9
    m.MASS_BALANCE = True

    # Manning: the infiltration table's roughness column is n
    m.LAW_OF_BOTTOM_FRICTION = 4

    # SCS Curve Number
    m.RAINFALL_RUNOFF_MODEL = 1

    m.storm = Storm(mm_per_day="design_storm_mm_per_day",
                  hours=6.0,
                  series="rain_series_mm",
                  record="rain",
                  tracers=0)
    m.infiltration = Infiltration(
        landcover="landcover",
        table=LANDCOVER_CN_MANNING, unmapped=LANDCOVER_UNMAPPED,
        uniform_cn="curve_number",
        steep_slope_correction="steep_slope_correction",
        antecedent_moisture=2,
        initial_abstraction=1)

    m.rating = Rating(measured="outlet")

    m.outputs = [
        series("FLUX", at="pour_point").chart(),
        series("FLUX", at="pour_point").station(),
    ]
    m.captions = {"FLUX": "outlet hydrograph"}
    m.review_title = "Review the storm, the catchment and the mesh band"
    m.sensitivity = (("water_depth", "peak"), ("outlet_hydrograph", "peak"))
