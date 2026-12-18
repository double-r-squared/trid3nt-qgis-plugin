# OpenQuake - the earthquake ground-motion engine

An OpenQuake run is one `job.ini` and the files it names, solved by GEM's official `openquake/engine` image, unmodified,
at the LTS release 3.23.5. The engine package is `engines/openquake/`; it sits on the runtime's skeleton the GeoClaw and
EPANET packages sit on, and the runtime's fill, review, journal and the one stager are shared unchanged. What is the
engine's own is the dictionary and its wrapper, the authoring of the rupture and the site model, the reads of the exports
and the worker. The first template, `openquake_scenario_shaking`, answers one question: how hard did the ground shake,
at every site of an area, in one earthquake.

## One wrapper over the whole job.ini

`scripts/extract_openquake_dictionary.py` runs inside the pinned worker image (`--network none`) and reads the engine's own
validation class, `OqParam`, with the documentation its module docstring carries, into
`modules/module_input/openquake.json`: every keyword of the release (194 rows, hazard and risk) with its validator's type, its
default where the class states one and its choices where the validator enumerates them. The input files a job names
(`rupture_model_file`, `site_model_file` ...) are the engine's own `KNOWN_INPUTS` spelled with the `_file` suffix. A keyword
the engine documents as INTERNAL is not exposed. The rows are never hand edited, and a test regenerates the file from the image
and holds it byte for byte. No row is mandatory: which keywords a calculation needs is the engine's own check, and the
workflow's refusals name the ones a scenario reads.

A keyword is stated by its engine name: `m.gsim = "BooreEtAl2014"`, `m.maximum_distance = 400`. A value is typed by the
dictionary at declaration, and `describe_keywords("openquake")` reads the help the engine documents for each.

## What a scenario is made of

The job is `calculation_mode = scenario`: one rupture, a ground-motion model, the sites, the intensity measures. The engine
states no default for the model, the intensity measures, the truncation, the distance or the number of fields; the workflow
refuses each unstated one before the gate except maximum_distance, which it derives when an extent and an event origin are available (`OPENQUAKE_KEYWORD_UNSTATED`).

**The rupture** is stated one way (`OPENQUAKE_RUPTURE_UNSTATED` otherwise):

- `rupture_dict`, the engine's own `{lon, lat, dep, mag, rake, strike, dip}`, from which the engine builds the plane with its own
  scaling;
- `rupture_model_file`, a NRML rupture file staged as `files={...}`; or
- `event_id`, a ComCat event. The origin (`usgs.comcat.origin`) states the hypocentre. Where USGS inverted a finite-fault model
  (`usgs.comcat.finite_fault`) the rupture is its surface: each subfault is one planar surface (its centre, strike, dip, length and
  width), at the model's own magnitude and the slip-weighted mean of the subfaults' rakes, written as a multi-planar NRML
  rupture. Where it did not (`FINITE_FAULT_NO_PRODUCT`), the moment tensor stands in (`usgs.comcat.moment_tensor`): Mw from the
  solution's scalar moment (Mw = 2/3 (log10 M0 - 9.1)), the stated nodal plane's strike, dip and rake, at the catalogue
  hypocentre, as a `rupture_dict`. The tensor publishes both nodal planes and does not say which ruptured, and an event may hold
  several solutions with none preferred, so `plane` (1 or 2) and, for several, `solution` are stated and never chosen; each
  refuses by code (`OPENQUAKE_MOMENT_TENSOR_PLANE`, `OPENQUAKE_MOMENT_TENSOR_SOLUTION`). The derived rupture is said in the run's
  notes and recorded as a derived input.

**The sites** are stated one way (`OPENQUAKE_SITES_UNSTATED`, `OPENQUAKE_SITES_AMBIGUOUS`):

- `vs30` with `extent`: the Vs30 raster inside the box, a site at every cell that holds a velocity, written as `site_model.csv`
  (`lon, lat, vs30`). The grid codes the ocean as 600 and ice, glacier and lake as 601 to 603: those are no velocity and no
  site, and the run says how many cells it dropped. The template fetches the raster (`usgs.global_vs30`) over the extent;
- `sites` or `region` with `region_grid_spacing`, with `reference_vs30_value`: a site's Vs30 is stated or measured, never
  defaulted (`OPENQUAKE_VS30_UNSTATED`); or
- `site_model_file`, staged.

## The template's judgments

`openquake_scenario_shaking` states what the engine leaves open, each with its reason on the template and overridable by name:
the ground-motion model `BooreEtAl2014` (the NGA-West2 model for shallow crustal earthquakes, which needs only the Vs30 of the
site), the intensity measures PGA, PGV, SA(0.3) and SA(1.0), a truncation of 0 (the median ground motion: each site's expected
shaking with no random residual) with one field. When maximum_distance is unstated for an event with an extent, the workflow derives it as the largest three-dimensional distance from the extent corners to the event hypocentre, rounded up to a whole kilometre, and records the reason. A stated distance wins. A subduction or stable-continent earthquake
needs another model, stated by name. State `truncation_level`, `number_of_ground_motion_fields` and a
`ground_motion_correlation_model` for stochastic fields.

## Classical hazard maps

`openquake_hazard_map` uses `calculation_mode = classical`, the same site-model path, and OpenQuake's own job.ini keywords. The source model logic tree and ground-motion logic tree are stated by filename, with their files and all source-model files referenced by the tree in `files`. The staged check refuses missing files before the run. Investigation time, intensity measure types and levels, truncation level and maximum distance must be stated. The template requests hazard maps at 0.1 and 0.02 probabilities of exceedance, following the OpenQuake AreaSourceClassicalPSHA demo; the values are editable. A model appropriate for the area and its tectonic regions must be supplied; no regional model is invented.

The mean hazard-map export is one point layer per intensity measure and probability of exceedance. The mean hazard-curve export is charted for its first site, with the longitude and latitude in the caption. No spatial interpolation is performed.

## Outputs

The engine exports CSV into the run directory; `openquake_metrics.json` names what it wrote. The `avg_gmf` table holds one row per
site with the geometric mean of the fields and their geometric standard deviation for each intensity measure. Each measure
publishes as one GeoJSON point layer (`mean PGA ground motion`, in g; PGV in cm/s) carrying the site, the value, the unit and the
spread on each point, through the render format set; the first is the run's record. A point layer draws as a reference symbol: the
vector publish has no graduated paint, so a value is read from the attributes.

## The worker

`workers/openquake/` is the official image at 3.23.5, pinned by digest, with one layer: a stdlib entrypoint and the container user.
The base image runs as uid 1000 with a bash entrypoint; a rootless docker daemon maps that uid to one that cannot write the
bind-mounted run directory, so the layer runs as the container's root (the host user) and clears the entrypoint. The container
runs `--network none` over the run directory: `oq run job.ini --exports csv --param export_dir=/data`, with a scratch HOME for the
engine's own database. The run is complete only with the exit code zero AND a non-empty file for every result the case names; the
worker states each in `openquake_metrics.json` (the engine version, the exports, and on a failure the last line of the engine's own
log) and the engine's exit verdict reads it.

## What is not here yet

Scenario damage and loss (a building taxonomy mapping and a fragility source are unsolved, and damage overlaps Pelicun), graduated point
paint, a chart of shaking against distance, and the Vs30 data-release COG (`usgs.global_vs30` reads the grid USGS ShakeMap
publishes; the data release's COG is not publicly range-readable).
