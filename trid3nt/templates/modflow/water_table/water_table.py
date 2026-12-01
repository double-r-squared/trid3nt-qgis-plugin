from trid3nt.mesh.tool import mesh_op, tool
from trid3nt.runtime.primitives import mass_balance, series


if "c" in globals():
    m = c.mf6_gwf()
    m.domain = find(data_class="hydrography", kind="basin")
    m.bed = find(data_class="terrain").steps("merge_surfaces", "interpolate_surface")
    m.saturated_thickness = find(data_class="aquifer property", of="aquifer_saturated_thickness")
    m.conductivity_layers = find(data_class="aquifer property", of="aquifer_hydraulic_conductivity").optional_find(
        instead_of="transmissivity")
    m.layer_surfaces = find(data_class="aquifer property", of="aquifer_layer_elevation").optional_find(
        instead_of="transmissivity")
    m.transmissivity = find(data_class="aquifer property", of="aquifer_transmissivity")
    m.water_table = find(data_class="groundwater level", of="water_table_elevation").optional_find(
        instead_of="water_table_depth")
    m.water_table_depth = find(data_class="groundwater level", of="water_table_depth")
    m.recharge = find(data_class="aquifer property", of="groundwater_recharge")
    m.streams = find(data_class="hydrography", of="flowline network", geometry="polyline")
    m.waterbodies = find(data_class="hydrography", of="waterbodies", geometry="polygon").optional_find()
    m.river_areas = find(data_class="hydrography", of="river areas", geometry="polygon").optional_find()
    m.observe = find(data_class="groundwater level", geometry="point")

    m.mesh_recipe = tool.build_mesh(
        mesher="triangle", kind="unstructured_tri", extent="domain",
        resolution_m="mesh_resolution_m", ops=[mesh_op("set_bed", source="bed")],
    )

    m.DISV_LENGTH_UNITS = "meters"
    m.TDIS_TIME_UNITS = "days"

    # one steady period: no storage package, so the length marches nothing
    m.Periods = [[1.0, 1, 1.0]]

    # an unconfined water table is the question
    m.NPF_ICELLTYPE = 1
    m.NPF_SAVE_FLOWS = True
    # Under the standard formulation a convertible cell an iterate drops below its bottom goes dry and never rewets, and a
    # steady water table dries whole; Newton-Raphson over measured terrain converges only under the complex solver preset
    m.NAM_NEWTONOPTIONS = "NEWTON"
    m.IMS_COMPLEXITY = "COMPLEX"
    # the preset's 0.1 m outer closure leaves a placed lake's budget open (71 percent short on the Des Moines lake); the
    # published complex-preset stream model closes at 1e-4 over up to 2000 outer iterations (ex-gwf-sfr-p01b)
    m.IMS_OUTER_DVCLOSE = 1.0e-4
    m.IMS_OUTER_MAXIMUM = 2000

    m.OC_HEAD_FILERECORD = "gwf.hds"
    m.OC_BUDGET_FILERECORD = "gwf.cbc"
    m.OC_SAVERECORD = [["HEAD", "ALL"], ["BUDGET", "ALL"]]

    m.Aquifer = {"saturated_thickness": "saturated_thickness",
               "conductivity": {"layers": "conductivity_layers", "surfaces": "layer_surfaces"},
               "transmissivity": "transmissivity",
               "water_table": "water_table",
               "water_table_depth": "water_table_depth"}
    m.Recharge = {"geometry": "domain", "layer": 1, "rate": "recharge"}
    # at the land surface: a stream drains the aquifer wherever the head stands above its bed
    m.Drains = {"geometry": "streams", "unless": "stream_width", "layer": 1, "elevation": "bed",
              "conductance": "drain_conductance"}
    # where a width is stated the lines are routed streams at the same land surface, in place of the drains
    m.Streams = {"geometry": "streams", "when": "stream_width", "layer": 1, "name": "streams", "width": "stream_width",
               "slope": {"field": "slope"}, "bed_top": "bed", "bed_thickness": "stream_bed_thickness",
               "bed_conductivity": "stream_bed_k", "manning": "stream_manning"}
    # a lake stands at the flat water surface the bed paints inside its polygon; its bed leaks both ways
    # where a width is stated, a lake drains into the line a flowline layer tagged by mark_lake_outlets leaves it by
    m.Lakes = {"geometry": "waterbodies", "stage": {"surface": "bed"}, "bottom": "lake_bottom",
             "leakance": "lake_leakance", "name": "lakes",
             "into": {"streams": "streams", "from_key": "permanent_identifier", "to_key": "receives_from_waterbody",
                      "when": "stream_width"}}
    # a river stands at the flat water surface the bed paints inside its polygon, and a drain in a cell it holds is not written
    m.Rivers = {"geometry": "river_areas", "flowlines": "streams", "layer": 1, "stage": {"surface": "bed"},
              "conductance": {"leakance": "river_leakance"}, "rbot": "river_bottom"}
    m.Wells = {"geometry": "well", "layer": 1, "rate": "well_rate"}

    m.outputs = [
        mass_balance().chart(),
        series("HEAD", at="observe").note(),
    ]
    m.captions = {"mass_balance": "water budget",
                "HEAD": "the water table at the observed well"}
    m.review_title = "Review the aquifer, its recharge and its drains"
