A template is ONE yaml file, `<template name>.yaml` (`telemac_rain_on_grid`,
`telemac_dye_release`, `telemac_sediment_plume`, `telemac_micropollutant_release`,
`telemac_bed_scour`, `telemac_eutrophication`, `telemac_channel_dredging`, `telemac_rain_on_soil`,
`telemac_do_sag`, `telemac_oil_spill`, `telemac_water_temperature`, `telemac_ice_cover`,
`artemis_harbor_agitation`, `tomawac_nearshore_waves`, `tomawac_wave_driven_currents`,
`telemac3d_stratified_flow`) with
three parts besides `model: telemac2d`, the bare model it is values over:
`values`, one flat name -> value map (a literal, a `{find: ...}`, a
`{ref: <value>}`, a `{text: ...}` that would otherwise read as a name, or a thing
the engine's vocabulary names with its own values, `{Sources: {window_s: {ref:
spill_duration_s}}}`; any value may be `{value: ..., reason: ...}`), `outputs`
(`reads`, `captions`, `sensitivity`) and `search`. It holds values only - never
a condition, a loop or an expression - and the contract is
`contracts/trid3nt_contracts/template_file.py`. A private input (the release
point, the spill window, the decaying substance, the gradation, a dredge's
levers) is declared by the engine's interface, never by the template. The rest of this page describes the class-form
packages that have not been split to a file yet.

A template is ONE file (`<name>.py`), its routing prose (`routing.yaml`) and
its retrieval phrasings (`corpus.yaml`), and NOTHING else - no helper module,
no function of its own - except where code that is not input has exactly one
consumer, which lives beside it. The file is VALUES, the whole of what is
passed in: the inputs it declares, a STEERING body of the module's own raw
keywords restated whole, the data rows it consumes - the DOMAIN it solves
over, the BED every node carries, whatever else this question reads - the
OUTPUTS it PLACES, the reads that need a place the user gives, with the
CAPTIONS that name them, and the door it hands them to. A comment stays only
where a passed value would otherwise be unclear: an unusual unit, a value
whose reason its name does not carry.

Prose has exactly one home each, and the file carries none of it: how the
question is FOUND - its summary, its routing, what it is not for, what it
returns - is the package's `routing.yaml`, which the registration renders into
the tool's docstring and refuses to import without; a VALUE's description, unit
and range are its module input JSON's (`../modules/module_input/`), hydrated
onto the declaration at registration; the run CONTROLS' one description each is
the framework's, beside the wire signature they ride on. A row may still state
its own words beside the slot it needs (`Input(EXTENT, desc=...)`): those are
the template's judgment about THIS use of the slot, and the slot's generic
description is not it. The template-grammar lint refuses a DOC name, a
controls= argument, or a desc= on a value input.

A template states NO MESH RECIPE either, unless the question cannot be asked
over the one the workflow builds from those slots: `rain_on_grid` and `rain_on_soil` triangulate a
catchment as a band, `agitation` punches a structure out of the water, and those
two state their own. Every other package lets the workflow own its stages - the
recipe, the seated settle, the inputs the mesh ask, the engine and the bed
declare - and states only what differs.

NAMED FOR THE QUESTION, NEVER FOR THE BODY. A template solves over any water:
drawn, picked, fetched or purely surveyed, with a river reach as ONE way to fill
the domain slot. So the folder is `water_temperature`, not `river_temperature`.

A template states NO OUTPUT OF ITS OWN. What the run writes, how each variable
is styled and what it is captioned are the MODULE's, stated once in its output
table (`../modules/README.md`); a template naming a printout list or a style row
is refused by the template-grammar lint. A question with no placed read lists
nothing at all.

ONE TEMPLATE PER QUESTION. A structural fork of the deck - a tracer, an oil
slick and a moving bed fill DIFFERENT slots, not different values - is a
different template, never a switch on a param. What varies WITHIN one question is
a composite that states nothing when it is given nothing: a decay rate, a wind,
a hyetograph against a constant rate.

## The templates

| folder | what it is |
| --- | --- |
| `__init__.py` | The package door. A template is imported for its registration, so nothing is re-exported here. |
| `telemac2d/` | Bare TELEMAC-2D steering inputs and native deck import. |
| `telemac3d/` | Bare TELEMAC-3D steering inputs and native deck import. |
| `artemis/` | Bare ARTEMIS steering inputs and native deck import. |
| `tomawac/` | Bare TOMAWAC steering inputs and native deck import. |
| `telemac_dye_release.yaml` | `telemac_dye_release` - a conservative plume down a reach, decaying when a decaying substance is named (its die-off presets are the template's values); its release is a Point slot whose name the tracer takes. |
| `telemac_oil_spill.yaml` | `telemac_oil_spill` - an oil slick on a reach: the floats' track beside the dissolved fraction; the oil presets are the module's values. |
| `telemac_bed_scour.yaml` | `telemac_bed_scour` - a mobile bed under a reach: the bed evolution off GAIA's own result, the bed over time and a marker beside them; the gradation presets are GAIA's own. |
| `telemac_channel_dredging.yaml` | `telemac_channel_dredging` - a maintenance dredge of a navigation channel: the fairway held at a design depth under the surface the run opens at, the spoil laid into a disposal area, and the dredged and dumped volumes read off the engine's own report lines. The water it solves over is the domain slot, its bed the published USACE survey merged over the terrain, and its reference profiles are laid along the domain's own centerline. |
| `telemac_sediment_plume.yaml` | `telemac_sediment_plume` - one settling class over a bed with no stock, so only what was injected deposits; the water it solves over is the domain slot and its bed the survey merged over the terrain. |
| `telemac_do_sag.yaml` | `telemac_do_sag` - an outfall's BOD load to the dissolved-oxygen profile downstream, drawn against the Streeter-Phelps closed form and its overlay on the WAQTEL module and the standard. The water it solves over is the domain slot walked downstream from the outfall, its bed the published survey merged over the terrain, and the profile is read along the domain's own centerline. |
| `telemac_water_temperature.yaml` | `telemac_water_temperature` - how warm a body of water gets under a week of real weather: the WAQTEL heat budget over the hourly RAWS record the `Atmosphere` composite carries onto the deck, and the temperature series where the ask places it. |
| `telemac_ice_cover.yaml` | `telemac_ice_cover` - when a body of water freezes over and how the cover grows: the KHIONE heat budget over the hourly airport record the `Atmosphere` composite carries onto the deck, the frazil it makes, the border ice that grows in from the banks, and the cover fraction and thickness where the ask places them. |
| `telemac_micropollutant_release.yaml` | `telemac_micropollutant_release` - a sorbing substance released into a reach: where it ends up dissolved, on the river's suspended sediment and on the bed, over the five tracers the micropol process appends. |
| `telemac_eutrophication.yaml` | `telemac_eutrophication` - what ONE PASS down an enriched reach does to it: algal growth on stated nitrate and phosphate, the nutrient drawdown, and the oxygen the growth and its decay drive, all read along the reach rather than over a season. |
| `telemac_rain_on_grid.yaml` | `telemac_rain_on_grid` - a storm over the domain this run solves on, to the peak depth and the outlet hydrograph, charted and placed as the station that carries it; the domain is the catchment traced upslope of a pour point or the basin the user drew, and the land-cover table its infiltration surface is read from is the template's value. |
| `telemac_rain_on_soil.yaml` | `telemac_rain_on_soil` - the same storm over the same catchment and mesh band, infiltrating by Green-Ampt (RAINFALL-RUNOFF MODEL 3): the conductivity at each node off the soil row's texture, the roughness off `rain_on_grid`'s land-cover table, the suction and saturated water content offered off the soil and the initial water content stated. |
| `artemis_harbor_agitation.yaml` | `artemis_harbor_agitation` - swell at the harbour mouth to the agitation coefficient behind a declared structure, `field("KD")` off ARTEMIS and its profile along the transect the workflow measures through the structure on the incident direction; the water it solves over is the domain slot and the structure's centreline becomes the footprint the mesh subtracts through the shared structure ingestion. |
| `tomawac_nearshore_waves.yaml` | `tomawac_nearshore_waves` - what the offshore swell becomes at the shore: the TOMAWAC spectrum carried in across the seaward rim at the sea state the wave slot read off a buoy, shoaling and refracting over the charted bed until depth-induced breaking takes it down; the height, the period and the direction charted at the matched buoy, and the breaking band drawn as the shape it is. Its domain is the water the coastline leaves inside the drawn window. |
| `tomawac_wave_driven_currents.yaml` | `tomawac_wave_driven_currents` - the current breaking waves drive along the shore: TELEMAC-2D coupled to TOMAWAC on one mesh, the wave field recomputed on the deck's own coupling period and its radiation stresses driving the flow, the speed and its two components charted beside the wave height at the matched buoy. Its domain is the water the coastline leaves inside the drawn window. |
| `telemac3d_stratified_flow.yaml` | `telemac3d_stratified_flow` - a body of water's column to its vertical structure: the column at the deepest node charted against the prescribed one, and the wind circulation read off the same baroclinic run's velocity column (TELEMAC-3D). Its domain is drawn or supplied, its bed the charted lake survey or whatever the caller holds, and the level it opens at the gauge that watches it. |
