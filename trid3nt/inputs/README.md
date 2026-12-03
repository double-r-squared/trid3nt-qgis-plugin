# `inputs/` - the typed inputs

What a user hands the system arrives in many forms - a canvas pick, a typed
value, a selected layer - and is read in one. Each kind here has
ONE ingestion function that takes every form and returns the typed value, and
one home for what is done with that value afterwards: where a point is allowed
to be, what a shape's lines are, how an AOI becomes the bound domain.

The engine-neutral SLOTS a solved run stands on live here too - the domain it is
solved over, the bed its nodes carry, the runs of its edge that carry a boundary
condition, the level it stands at, the flow an inflow carries and the line a
placed read follows. A raster engine fills the first three with a grid, so none
of them belongs to an engine package.

Nothing here knows a template, a question or an engine. A slot names the kind it
takes and the role it plays; the ingestion is the same for every slot of that
kind, whichever workflow or route asked. A user's own FILE is an input of the
same standing, and it enters here too.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The package surface: the kinds and their ingestions. |
| `card_estimate.py` | The runtime half of the confirm-card contract: a provider's `CardEstimate`, and the lookup and call of a provider a `GateSpec` names by dotted path. |
| `chain.py` | Deferred fetch and pipe declarations for a model's data inputs. |
| `link_values.py` | Formats and typed conversions at data-link boundaries. |
| `domain.py` | `Domain` - the closed polygon a run is solved over - and `domain`, its ingestion from a drawing, the user's layer, a fetched waterbody or a typed ring; the runs a producer cut its polygon between and the COMPANION geometries it measured beside the polygon (a centerline, an outlet); the outer ring a mesher's extent reads, and the point inside it a nearest-site query ranks against. |
| `bed.py` | Read one bed raster or stated depth on the run's vertical frame, then observe its coverage. Soundings and surface composition use explicit routines. |
| `coverage.py` | Coverage observations, scoped repair proposals and exact shortfall acknowledgements. Strictness controls whether an unresolved wet hole refuses. |
| `boundary.py` | `BoundaryRun` - two Points on the domain's edge and a type (`wall`, `inflow`, `outflow`, `open`, `rating_curve`) - and `boundary_runs`, its ingestion from drawn lines, typed rows or a producer's own runs; the faces each run prescribes, walls excluded; and which types the water CROSSES, which is the edge that is not shoreline. |
| `fields.py` | The one reader of a fetched record: `records` gives a `Record` per feature, its members (`value`, `series` - JSON reading objects by the keys its member names - `time`, `site`, `datum`, `quantity`, `depth`, `above`, `accuracy`, ...) read through the field map its source states, `raw` every field untouched; an unmapped member, an empty field and an untabled code each refuse `FieldError` by name. `produced_by` names the source a registered layer came from. |
| `observation.py` | `Observation` - one measured value with where, when and how far away it was measured and the published accuracy of the reading and of its gauge zero (`Accuracy`, never a refusal) - and `observation`, its ingestion from a fetched or supplied point layer (the nearest reporting site, the unit the slot reads) or from the number the caller stated; the sentence the run journal carries about the sample's age. |
| `wave.py` | `Wave` - one measured sea state as the record reports it: a height, a peak period and the bearing the waves come FROM, with the buoy that reported them - and `wave`, its ingestion from a fetched buoy record: each quantity read off the window its source maps as `height`, `period` or `from_direction`, at the moment the run opens at. What a deck forces its boundary at is the engine's reading of the three. |
| `weather.py` | `Weather` - one station's record as a series per quantity, each in the unit `UNITS` states for it, on a clock that reads zero where the run opens, with the reason beside any quantity the station is short of - and `weather`, its ingestion from a fetched or supplied station record: the nearest station whose record brackets the run's window (nearest to the point the row names, else to the middle of the run's domain), the members its source maps and the unit each states (a quantity it does not map is one it does not report), and the humidity closure that states vapour pressure, relative humidity and dew point off whichever one was reported. |
| `soil.py` | `Soil` - the Green-Ampt parameter rasters of the ground under a run, by quantity - and `soil`, its ingestion: the matched sand fraction and the silt, clay and organic carbon produced beside it on the same grid, composed through `derived`, beside the `green_ampt_parameters` tool the module registers (the USDA texture class and its Rawls et al. parameters). It fetches nothing; a missing fraction or another grid refuses as the tool does. |
| `rain.py` | `Rain` - the depth that fell in each interval, in millimetres, each instant opening its interval, at the record's own cadence (the median gap between its stamps; a gap of one and a half cadences or more is a hole and refuses) - and `rain`, its ingestion from a fetched rainfall record: the instants under the source's `time` member, the depths under its `series` member, in that member's unit. |
| `line.py` | The LINE a placed read is measured along - a producer's own centerline, a drawn polyline, a line layer or typed vertices - read as ONE geometry, so a profile down a reach and a profile across a lake are the same read. |
| `review.py` | The input review the SDK asks before a run and the one registry of what answers it: `register_gate`, `gate_input_review`, `gate_draw_input`, the mode and `no_session`, and `unattended`, the stance of a caller with no person to ask, under which every gate proceeds labeled and the AUTO setting is never read. |
| `run.py` | `FinishedRun` - one finished run of this case: its journal record, the case section and files its deck was staged with, and the mesh it solved on - `run`, its ingestion from a run id or the handle the case shows for one of its layers, and `case_run`, the run a row nobody named takes: the case's one finished run of the engines it takes, of several the one confirmed on the review card (newest first, AUTO the newest), none refusing by the engines' names. It refuses a run no layer of the case lies under, one with no record or one that was stopped, cut short as a check run or did not reach its own correct end, one of an engine the reader does not take, and one whose staged deck or kept mesh is gone. |
| `mesh.py` | A MESH the caller already has - read off its artifact record, held to the kinds the engine solves on, refused with no bed painted on it or off the run's domain, and handed on as the record a built mesh is. |
| `temporal.py` | `Series` - a measured record, frozen: instants on the run's own clock, values and a unit - the quantity classes, and the explicit unit table a record is read in, where a unit nobody listed refuses by name. |
| `bound_domain.py` | The `Domain` environment - the current spatial extent every spatial producer reads implicitly, bound for one run and read by an ingestion that needs the ground the run stands on. |
| `run_notes.py` | The note and coverage channels of the run in progress: `journal_note` and `cut_coverage`, which an ingestion says something through, with the bind, drain and read that open and close each. Each note is also a `note` event of the run log; outside a run it only logs. |
| `accept.py` | The ACCEPT RULE of one input of a registered tool: an input of a tool no workflow stands behind, annotated with a slot, takes what that slot's ingestion reads, an input whose annotation enumerates its values takes one of them, and a typed input takes what parses as its type; a case layer is taken as its uri. `offers` lists exactly the case layers and choices that same rule takes, which is what a card's dropdown shows. |
| `input.py` | `Input` - the ONE declaration a run is handed anything through: a value (default, bounds, unit, its accept rule) or a row (a type, a need, a producer, the shape it takes, the one `stated()` standing of the user may state one), named for the attribute it is written under; `declared`, the Inputs of a class body in body order; `hydrate`, the values a module input dictionary's own section takes onto that body before it is declared. |
| `validate.py` | `scalar` - the ONE number check, wherever a value is first read: against its declared bounds, out of them refuses by name with the position it was read at and the rule that states them; a number stated in the wrong kind refuses rather than parsing. Both an `Input`'s accept rule and a keyword's slot read through it. A refusal names the value and never restates the range: the range is read once, where the schema is read - the docstring line and `describe_keywords`. |
| `cloud.py` | `cloud` - the weather ingestion held to the one quantity `cloud_cover`: the nearest source whose record brackets the run, its cloud as an octa series on the run's clock; a source that states cloud as sky-cover categories says so on the run (`CLOUD_COVER_FROM_ASOS`). |
| `slots.py` | The TYPES a row states (`DOMAIN`, `BED`, `LEVEL`, `DISCHARGE`, `OBSERVE`, `LINE`, `EXTENT`, `WEATHER`, `CLOUD`, `RAIN`, `SOIL`, `WAVE`, `MESH`, `RUN`) and each one's facts - which ingestion it reads through (named, so the runtime reads the facts without importing the ingestions), whether it reads a record or takes the number itself, what the row told its slot about the value, and what the canvas offers for a slot a user fills by hand. |
| `instant.py` | An INSTANT - the moment a run is about - and `instant`, its ingestion from a date, a datetime or a trailing-Z timestamp; `instant_or_none`, the lenient read of a stamp a source or a surface states (unreadable is `None`); `day`, the calendar day a daily record is asked over; and the `event_time` coercion the wire route passes through. A value that does not parse refuses rather than reading the latest. |
| `structure.py` | A STRUCTURE - a built thing in the water - ingested as the FOOTPRINT it occupies: a surveyed centreline given its declared width, or a polygon used verbatim. A centreline bounds no area, so subtracting one removes nothing. |
| `point.py` | `Point` - one location with an optional name - and `point`, its ingestion from a pick, a pair, a `"lat,lon"` string, or a point layer (a place name refuses, naming `geocode_location`); the pick-or-wire coercion; containment in a domain, the move onto a wet node, the UTM projection and the context layer. |
| `extent.py` | `Extent` - one lon/lat box with an optional name - `as_bbox`, the one coercion of four numbers (a sequence or text) into a finite box, and `extent`, its ingestion from a bbox pick, the canvas AOI, four numbers or a layer's bounds (a place name refuses, naming `geocode_location`); and what a box means against another - the same extent, or overlapping ground. |
| `shape.py` | `Shape` - one feature collection with an optional name - and `shape`, its ingestion from the draw, a stored layer, a geometry or typed vertices; its `polylines` and `polygons`. |
| `series.py` | `align` - one measured record onto the clock a reader reads it on: the quantity class picks the move (a rate conserved, a state interpolated, a class label to its nearest neighbour), the unit is converted, a hole wider than the bound refuses, and the stamp says what was done; `quantity_class` reads that class off a source's own row. |
| `geometry.py` | Reading a GEOMETRY SOURCE - a layer object, its uri, a path or inline GeoJSON - flattened to its geometries, the one UTM-zone rule, and `artifact_class`, the raster, mesh or vector class read off a supplied artifact's suffix. |
| `user_input.py` | The user-input species: clicks, sketches and typed values, normalized once per SHAPE, with the coercions that carry the wire route through the same normalizers, and `WireArgsError`, the refusal of wire arguments that cannot be coerced. |
| `layer_fields.py` | Reading one field off whatever shape a fetched layer arrived in. |
| `vertical_datum.py` | The ZERO two sources count from - read off the layer that states it, or off the row a bare name declares - and the refusal that names the two when they differ or one states none; `onto_frame`, which reads any source on the RUN's own vertical frame through the shift the source publishes about itself, else the offset the runtime fetches between the two frames at the point the run stands on. |
| `user_layer.py` | A file the USER pushed in: staged to object storage, validated and converted, then minted as a layer on their case with origin `user`. |

## Subfolders

| subfolder | what lives there |
| --- | --- |
