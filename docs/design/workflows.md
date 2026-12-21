# Workflows - a template over one engine module

A template supplies default values for one engine module. River templates state their searches, deck values and output reads in one yaml; TELEMAC owns their input rows, oil presets and oxygen-profile output builder. Mesh templates declare a mesher and its ordered recipe in `templates/meshes/`; model templates select one through `mesh: {template: name}` and may state operation arguments under `values`. Wave and 3D templates use their engine interfaces and named coastal mesh recipes; the steering filename is a stated run value and the TELEMAC-3D interface uses its horizontal-level count as the sensitivity lever. The GeoClaw tsunami and storm-surge templates are values over the GeoClaw interface: named grid recipes, and the tidal datum and the rupture's rise shape as stated values. The bare interface owns the input types,
coercions, measurements and presets used by its pieces. A value script assigns searches, native keywords and output reads on that interface. The library loads the script as a namespace
for the engine workflow and reads its routing prose and queries from the adjacent YAML file. A FILL puts a value
into each input, which ACCEPTS it or REJECTS it naming the remedy; a READY fill
launches on an explicit act, and the engine's run is straight-line code in one order - full
fill, mesh, settle, one review, solve. The launch is split at its deck: the engine's `prepare` runs up to and
including the written, checked deck and the run gate's ask and returns a `Deck` (the fill, the run's tag, the staged
run, what the run said on the way); its `solve` hands that deck to the box and publishes. The daemon calls both in
order on a direct launch (`Workflow._launched`). The SDK resolves and prepares through `Model.run()`.
A chat review uses `run(plan=True)` and executes the approved script's `run()` after the handoff checks. The skeleton is `runtime/workflow.py`; the TELEMAC
facade is `engines/telemac/workflow.py`, the MODFLOW one `engines/modflow/workflow.py`, the GeoClaw one `engines/geoclaw/workflow.py` and the EPANET one `engines/epanet/bare.py`. The
publish is the runtime's (`publish_reads`, `runtime/primitives.py`): each engine hands it
how a solved module is opened, its module table of what the run wrote, and the run's record.

## From-zero entry points

Each primary engine module declares a bare workflow (a `Declared` row in its `bare.py`) alongside its template prefills. The bare callable
uses the module dictionary, checked deck, solve and journal. Its input lookup and the SDK use the same
keywords. Use `help("template:mf6_gwf")` for complete input descriptions, or name the native
module to read its keyword dictionary.

The TELEMAC-2D and GWF bare entries also accept spatial assembly over explicit `domain` and `bed`
inputs. A component's reads determine which point inputs are seated. A missing required Point
uses its name and input description in both Python and the click request. The river search window
bounds the reach request. NHD waterbody polygons and complete watershed delineations carry their
own boundary into the run.

## Data chains in the SDK

A mesh template opens as `c.mesh(name)` and its operations are written as one
`.pipe` per line. Piping an existing operation updates its arguments; a new
operation is inserted at its declared phase. Planning folds appended mesh
assignments into that chain, preserving written order after generation.
Template search includes model and mesh declarations. When scoped to a model,
it returns mesh templates of kinds the model accepts. A mesh rank resolves from
the case's last template search and is written as its name and rank comment.
`m.mesh.find(query)` searches the selected mesher's operations; its `pipe(k)`
chooses a ranked operation and writes its name and rank on the mesh chain. `help('mesh_op:<name>')` (or the bare operation name) answers one operation with its phase, a description, its parameters with meaning and default, a worked `.pipe` call and its published references, all read from the operation's one declaration, `mesh/meshers/om2d_discovery.yaml`; `help('<mesh template>')` lists the template's mesher, values and ordered operations. An operation a recipe cannot supply the input of (`multiscale_sizing_function` needs a list of sizing grids) refuses at plan time with `MESH_OP_NEEDS_INPUT` and a hint.

A case script can assign a deferred data chain to an input. The template supplies
the recipe, the case script holds the editable declarations, and the lock records
the fill. A template yaml may state the same chain as `find`, `fetch`, and `pipe` values, with pipe operations named in the engine vocabulary and intermediate chains referenced by `{ref: name}`. A Python variable holding a link can feed multiple inputs. Each shared
link is evaluated once within the fill.

```python
terrain = find("terrain").fetch("usgs.three_dep.one_3_arcsec", source="3dep")
m.bed = terrain.pipe(prepare_bed, libraries=("numpy",), to="inputs/bed.tif")
```

`find` states the data class and its search context. `fetch` names a registered source
or a rank and takes its request overrides; an empty fetch refuses with the ranked options. A request
edit uses the pinned source. `pipe(fn, **kwargs)` passes the whole result to a
Python callable. A TRID3NT routine uses its native inputs and the lock records
its registered name and code version. Linked keyword values carry the digests
of their results.

### Case-scope links

A link assigned to a plain variable that no model slot consumes resolves without a model, at the place and
window its `find` states (`place=` a point, box, GeoJSON or a place name; `window=` an instant or a start
and an end), else at the case's pinned area. It reaches the map through the fetch's `purpose`, and its rows
are pinned in the lock's link table under `scratch`. It resolves when its case plans (`m.run`), or when called:
`link.resolve()` inside `with case.bound():`, or in the case's own case.py; an unbound call refuses
`CASE_UNBOUND`. A replay reads the pin and fetches nothing.

A variable whose class fits exactly one free slot of the model is bound by a visible `m.<slot> = <variable>`
line written into case.py before the model runs, and is then read at the model's place and time, as a link
stated on the slot is. A slot the person stated, a slot two variables fit, or a variable that fits two slots
is left alone. A slot nothing binds fills from the template's own find.

`find` reads free words for what they state without ambiguity: a class name, or the one class every source
whose own discovery text holds the words serves; bracketed coordinates or a capitalised place name after a
preposition; ISO dates, a month and year, or a year after a preposition. What the words leave open reads `...`
and refuses `CASE_VALUE_REQUIRED` at its line. A bare place name is geocoded through `geocode_location` and
pinned in the lock, so a replay asks nothing.

### The plan's checklist

`m.run(plan=True)` reports every open slot, not the first refusal. The plan's `Form` carries a checklist, one row
per data slot, case-scope link, `...` and refused input, and `Form.__repr__` shows it after the verdicts: `resolved`
(the source and the pin the lock holds), `needs pick` (the ranked list of a refused choice), `needs value` (a `...`
at its case.py line, `CASE_VALUE_REQUIRED`, or an input nothing stated), `refused` (the typed code and sentence) and
`blocked` (it stands on an open input, named). The fill leaves an input a `...` holds unanswered, evaluates every
other slot and case-scope link, and pins the ones that resolved in the lock beside the refused, so a replay reads
their pins and a blocked slot keeps the pin it held. `Form.refusal` leads with the code of the first open row found
before the fill (a `...` or a case-scope link) and says the fill's own refusal after it; a refusal that is not per-slot
(a changed case.py, a template drift, the deck check) stays the plan's one refusal. A plan with every row resolved
reads ready. `m.run()` keeps the first refusal and carries no checklist.

### The pick batch

`pick(decisions)` (`from trid3nt import pick`, inside `with case.bound():`) writes a turn's decisions into the bound
case's case.py, then plans once and returns `Picked(text, diff, result)`; `text` is `Form.__repr__`, so the checklist
above is the feedback of a batch. A decision is `{search: "q<n>", k | name, on, values, provenance}` and carries
decisions and typed values, never code. Every `search` made inside the binding is held by the case under `q<n>`
(never reused, one numbering per case); with no `search` a decision takes the last of its `kind`, else the last
search. A decision per kind is the smallest edit of case.py:

| kind | edit |
| --- | --- |
| source | `on = find(query, place=..., window=...).fetch('<source name>', <required parameter>=..., **values)  # rank k of n: ...`, or the slot `m.<slot> = ...`; an existing assignment of `on` is replaced |
| templates | `m = c.model('<template name>')  # rank k of n: ...`; each of the decision's `values` (an input or keyword) is stated on its own line, and `m.<input> = ...` stands for each required input it leaves open |
| algorithms | `on = on.pipe(<entry>, <required argument>=..., <approved setting>=...  # from settings: KEY, **values)  # rank k of n: ...` after the last assignment of `on` (a slot assignment is wrapped in place); a routine is its imported alias (`from ... import <routine> as _trid3nt_<routine>` is added), a QGIS algorithm its id |

Each line is the one the plan's expansion writes (`Source.link_arguments` renders both), so the plan after a pick makes no edit to it. A source's parameter that only the model's own place answers (`seed_point` with no place in the search) is left to the plan.
| settings | `m.run(settings={NAME: value})`, merged into a literal `settings=`; a person-only name refuses |
| keywords | one assignment line, `m[...] = value` or the module's own spelling, `...` without a value |

The command takes the rank the search showed; case.py gets the entry's name, so a later ranking cannot change what the pick chose. Every choosing verb (`.fetch`, `.pipe`, `.pick` on `find(...)`, `link.find(...)` and `c.model(...)`) takes a rank or the row name through one path, and builds the same node either way. A rank typed by hand (`.fetch(k)`, `.find(query).pipe(k)`, `.pick(k)`) is rewritten to the name, with its rank comment, by the plan or a run, and the case replays the same.

Template decisions apply first, since the slots the others state exist only after them; the rest apply in the order
given. A required argument a decision leaves out is `...` in case.py and the plan lists it as needing a value.
The batch refuses whole, before any edit, for an unknown handle, a `k` outside the search's rows, a name no row
holds, a field a decision may not carry, a setting with no value or a person-only one; it refuses
`CASE_SCRIPT_CHANGED` if case.py changed while it was edited. case.py is written once every edit has applied; a plan
that cannot run (a `NameError` in the script, no model declared) returns `plan failed <code>: <sentence>` and
leaves case.py as picked. The daemon logger records, per batch, the decisions JSON (with each value's stated
`provenance`, never detected), the case.py diff and the exact text returned. A rank names the entry the search showed
only where the search is scoped as the expansion ranks: an algorithm search states `context={"on": <link or port>}`.

The pipe reads a vector as a GeoDataFrame with its CRS, a raster as a rioxarray
DataArray, and a temporal record as a pandas Series or a DataFrame with a
DatetimeIndex. Scientific metadata is retained with the result. Vector slots accept
GeoDataFrames, geo-interface geometries and paths, with explicit CRS converted to
longitude/latitude at ingestion. Raster slots accept georeferenced DataArrays and
paths; a time-varying raster must have a time selected before it fills a slot.
Observation and rain slots read timestamped Series with their stated units and
preserve gaps and the selected observation time. Unsupported scalar, mesh and run
pipe inputs refuse by name. Each branch decodes a fresh value. The cache key includes callable identity and source,
effective arguments, upstream digests and library versions. Closures, functions
that read implicit globals and callables without stable source run each fill
and issue a note. Eager Python runs as the script executes. The lock records the
file, line and digest of each value stated on the model.

The lock's versioned `chains` table records each model's links by scoped address,
its slot bindings and coverage evidence. Links record exact calls, dependencies,
versions, digests, status, format and kept files. Fetch records include their
source, request, rank and candidate count. An unchanged link with kept bytes
checks them against its pin. An unchanged link whose bytes were dropped
recomputes and refuses if its new result differs. Editing a link invalidates
links that read it. Link records are committed as a graph after the fill
succeeds, using the case hold and atomic lock replacement.

`to=` keeps the link result at a named path under the case directory. An
existing path must belong to this link and match the result's digest. Automatic
checkpoints use `data/<hash>.<ext>` and follow `RETENTION`. Link and pack
carry the graph's retained files. Existing fetched and model rows remain
readable. Run the case script to replay its data declarations.

`m.tidy("format")` makes one model's declarations in `case.py` contiguous, in the template's input order; a
declaration's comment lines and trailing comment travel with it, every other line stays, and a declaration that reads
`m` refuses `TIDY_ORDER_DEPENDENT`. `m.tidy("fold")` needs a planned lock: each slot whose final link result is held
in the case is assigned that file's case path, the script it rewrites is first copied to `case.source.py` (written
only when absent, else `TIDY_SOURCE_HELD`), and the other kept files are listed in a trailing comment. With nothing
held (`RETENTION` 0) it refuses `TIDY_NOTHING_HELD`. Tidy deletes nothing and has no restore verb.

`export_case(case, dest, data=False)` and `Case.export(dest, data=False)` zip a light case: the folder minus `runs/`,
`cache/` and every file the lock pins except the held template sources. It opens and replays by refetching; a source
that now answers other bytes refuses `DIGEST_MISMATCH`, and one that no longer answers refuses with its own error.

Inputs still validate and coerce the values handed to them. A place name handed
to a Point or an Extent refuses naming `geocode_location`.

- READING ONTO THE RUN'S OWN FRAME at ingestion - a record onto the engine's
  time step and the unit its slot reads, a surface onto the run's vertical
  frame, an upload onto the store's lon/lat frame, a MODFLOW raster onto the
  sheet's length and time units (a raster publishing no unit refuses). Each is
  the slot's own coercion, never a row a template writes.
- BED COVERAGE. The bed slot reads one raster on the run's vertical frame or
  a stated depth. It reports the raster's land and wet shares, with provenance
  from any applied coverage operation. A wet hole can propose a second eligible
  source, interpolation of the wet cut, or an acknowledgement of the scoped
  observation. The plan writes the accepted choice into the case's input graph.
  The explicit merge keeps the earlier surface's measurements and the optional
  seam blend uses `MERGE_BUFFER_CELLS`. Survey points require the `grid_soundings`
  operation. For GeoClaw the engine still reads its own ladder of rasters and the
  bed repair choices leave that ladder alone. An unresolved wet hole warns when
  strict is off and refuses when strict is on. Subsequent mesh validation
  still refuses any node without an elevation.
- A FETCH reading its source onto the asked window and spacing. The kernel a
  row states is how that source's pixels are read; a grid past the pixel
  budget refuses naming the spacing to re-ask at.
- A MODULE'S CAPABILITY - the mesh's own operations, engine keywords, engine
  actions, forcing composites and outputs - stated by the person or the model
  on any run, whether or not a template uses it.

## Inputs

An engine's interface (`engines/<engine>/bare.py`) declares the inputs a template may assign: `Input`
rows (`inputs/input.py`) that a run is handed anything through, each by its name; a template is a yaml
file that assigns values to them and holds no declaration of its own. An `Input` is a VALUE or a ROW,
told apart by what it states:

    spill_duration_s = Input()                      a value on TELEMAC: its
                                                     schema and prose are the
                                                     module input JSON's row -
                                       {"bounds": [1.0, 86400.0], "default": 300.0,
                                        "units": "s", "desc": "Finite pulse injection window"}
    bed       = Input(BED).find("bathymetry")              a class the match fills
    gauge     = Input(LEVEL).find("water level series")    the match fills it, and
                                                           nothing measures it it REFUSES
    rivers    = Input().find("hydrography", geometry="polyline")
    dredge    = Input().find(geometry="polygon")    the user-prompt fetch: the
                                                    person draws it or hands it in
    mesh      = Input(MESH).stated()                the user MAY state one;
                                                    unstated the run's own
                                                    machinery answers it

A VALUE states its default, its bounds and its unit, and a value outside the
bounds refuses by name (`Input.accept`). Where the engine keeps a module input
dictionary, that state and the value's prose are its `inputs` section - one
entry named for the module beside the engine's keyword rows - and the interface
takes them onto its rows when it declares them (`hydrate`). A template
therefore assigns values and chains, and the section is the only place a
value's bounds, unit, type and description appear (a default is the template's
to state); an engine with no dictionary section states the fields on the row itself, as the GeoClaw interface does. A
value outside its bounds refuses by name wherever it was stated. One with no
default that is not stated-only is REQUIRED: left unstated, the fill refuses it
in every mode, so a world value nothing measures is stated by the caller and
never started from. The model reads the same fact twice off `Input.required`:
the input is listed in the tool schema's `required`, and its docstring line ends
`required`. A ROW is never listed - one left unfilled is matched or
handed in before it refuses, and the refusal is the honest end: there is no
absence, no authored sentence about what the run did without, and no eager
asking. A row STATES its slot as its type - `Input(BED)`, one of the types in
`inputs/slots.py` - or the producer that fills it
(`Input(tool(...))`; the producer is the runtime's, `runtime/data.py`)
and is named freely; a row that states neither is a plain one, read by whatever
declared it. A class the stated slot does not read refuses where it is written.
`find(geometry=...)` with no class is the USER-PROMPT FETCH - the shape the
person draws or hands in, absorbing what they supply (`find(data_class=...)` with a class is the
catalog match, and a geometry with it is the shape the matched source is read
as). `stated()` is the ONE standing of "the user may state one; unstated the
run's own machinery answers" - the supplied mesh the builder replaces, the
mesher's own edge, the moment a dated source asks for at its own parameter -
and carries no verdict, no refusal and no sentence.

An input that declares `empty_allowed` accepts a searched empty result. A case pins it as
`m.<name> = None  # none within the domain`; deleting the line searches again. `None` is a
stated absence on such a row, while `...` is a missing value. A source failure refuses.

A stated-only input may also be the one a PART of the template is composed on,
and the part is composed only when the input is stated - there is no
conditional primitive, only the seams the parts already ride. A coupled body
whose `given` inputs all hold nothing states nothing (an unstated decaying
substance leaves the dye conservative); a world measurement (`Measured`) whose
`value` input holds nothing is not taken, and what is set on it is not composed
either - the profile read `along` it. A harbour has no structure slot: what stands in the water is cut out of the
domain line (`m.domain = <water>.pipe(cut, breakwater)`, the breakwater a polygon, a line widened with
`.pipe(buffer, width_m=...)`), and the domain records each part cut. The mesh meshes the domain, so a cut's outline is
shoreline; ARTEMIS reads its reflecting faces and the transect centre from the domain's recorded cuts. A domain with no
cut is the free field: no reflecting face and no transect. A value whose meaning is the part's - the
reflection coefficient of the cuts - is stated with that part and only with it, and the author that reads both
refuses either alone by name. Composing a part from an
ad hoc script that edits the composition, beyond the parts a template declares,
is a stated requirement no seam carries yet.

A POINT IS NEVER INVENTED AND NEVER MOVED. A point is stated, or
supplied by data (a matched gauge, a measured site); nothing derives one - no centroid,
no box centre, no fixed fraction along a reach. A placed point (`Placed`) whose input
holds nothing places nothing, and nothing read at it is composed. Before an engine uses
a stated point, its placement calls the one shared check (`inputs/point.py`
`require_viable`) with the engine's own reading of where the point lands - TELEMAC's
nearest mesh node, which must hold water at t0 off the rim, inside the domain polygon;
MODFLOW's containing cell, which must be one the run solves (`DISV_IDOMAIN` not zero) -
and a point that misses refuses `POINT_NOT_VIABLE`, naming what it missed and carrying
the nearest viable site as a hint. The point itself is never relocated: the deck states
it where it was stated. A pure seed - a point read only to locate a fetched domain - is
`stated()`: a supplied domain never reads it, and a domain the match must locate with
no seed refuses `DATA_NEED_UNPLACED` naming what to state. While the run has no
domain yet, the search that finds it (and any row asked before it) is placed in a box around
the stated point: the row's own `span_km` either side, else the `AROUND_PLACE_DEG` margin a
point is read with everywhere (`fill._about`). A bound domain's own box wins.

TWO READS OF A POINT CARRY DIFFERENT WEIGHT. A SOURCE point - a release, an outfall -
changes the physics, so it goes through the check above and refuses where it misses. A
PROBE is a read AFTER the run: it never changes the solve, it is never a template
input, and a click replaces it - the dock's Probe click has QGIS read every visible
mesh layer's painted group at the point over every saved time, as the map draws it,
and charts the series; a point inside no face reads "outside the mesh". Within a run,
a station is the DATA'S SITE: a template's grounded series is read where the record it
compares against was measured (the matched gauge's own `lon`/`lat`), never at a stated
override and never at the site whose record forced the run. There the check is
containment, not viability - a site the mesh or grid does not hold composes no series
and the journal says so with its site and distance; an observation stated as a number,
which stands at no site, composes nothing and the journal says that; neither refuses
the run. A wave run's station is matched as its own OBSERVE row, one buoy nearest the
window and never the boundary's own; when the only buoy the row matches is the one the
sea state came from, the observation is taken out of the run's reads before the sheet
fills or any output answers at it, and the journal says there is no independent check.
An observation row that names no `at` (a river template's level and discharge) ranks its
sites against the question's own seed, the point the domain is found from, and takes the
nearest; it is never ranked against nothing, which would take the source's first row.
Nearest the seed is not proof of the same water, so on a RIVER RUN (a domain cut along a
flowline, which carries its centerline) a matched record's site is a candidate only when it
stands inside the domain AND NLDI's own NWIS index (`usgs.nldi.navigation`
`nwis_site`, never a snap of its point) lists it on a flowline of the main stem walked UM
and DM from the release, each the run's reach length (`fill.py::_off_the_reach`); every
site left out is named on the journal with why, and a record whose sites are all off the
reach refuses `OBSERVATION_OFF_THE_REACH` naming each. The reach is cut DOWNSTREAM of the
release, so the INFLOW's discharge (and only it) is also read off a gauge outside the domain
that NLDI lists on the UM walk, ABOVE the release: on the release's own flowline, which
both walks hold, that is the smaller measure along the line, NHDPlus digitizing it the way
it flows (`domain.py::above_on`, neither point moved); the discharge row is asked over the domain's box
joined with the UM walk's (`fill._with_the_upstream_stem`), so such a gauge is in the answer at all. A level or an observation is a target
on the solved water and stays inside the domain. A National Water Model reach is placed by its own
`feature_id`, which is an NHDPlus COMID, against the same walks (no NWIS lookup): inside the domain it
is kept on the stem and off on a tributary; outside it, on the UM walk, it is the inflow's discharge
only, its own reach on the release's flowline counting as the release's (a reach-wide value has no
point along the line). A station of a network NLDI's index does not hold (not NWIS's own `site_no`,
not NWM: NWS, CO-OPS, USBR) is placed by the reach-cut domain alone - inside it it is a candidate,
journaled as placed by the domain alone; outside it it is off, never the inflow. Each network stays its own fetch row. A record
handed in, and a run whose domain is no river reach, rank as before. The gauge's
published drainage area is not checked against the reach's.

AN OBSERVE ROW IS READ AT AN INSTANT AND MAY TAKE A SET. `find(data_class=..., when="snapshot")`
names the run input holding the instant the record is asked and read at, apart from the
moment the run opens at; unstated, the row reads at the run's moment as before, and a
stated instant spans no forcing window. An unparseable instant refuses by its input's
name. The reading keeps the instant it was asked at, and a check reads the saved time
the reading's own window holds (thirty days back, a day ahead), nearest its sample; with
no saved time in that window it reads the nearest saved time and the journal names it
and how many days away it is - never the nearest silently.
`find(data_class=..., every=True)` takes every site the window holds rather than the nearest, and
a read placed at the set is each site through the engine's own one-site read: a site
the mesh does not hold is left out and journalled, never moved, and the checks publish
as ONE comparison chart (measured across, modelled up, the line of agreement) through
the chart format. A read that checks nothing at a site has no comparison and refuses.
`find(data_class=..., measured="solute")` names the run input stating WHAT is measured in the
source's own word ("Boron"): the source is asked for that word in place of its
vocabulary's word for `of`, and a row that cannot be told it (no `need:of` ask) leaves
the match. `of` still names the published variable and its unit.

Values lead the wire and rows follow, each in body order, and the generated
docstring documents both in ONE section: required values, defaulted ones, then
the stated-only ones and the rows.

Prose has exactly one home each: how the question is found - summary, routing, what it is not for,
what it returns - is the `search:` block of a template's yaml, or the entry's row of its engine's
`entries.yaml` for a bare model or a stage, read at registration and refused when short a required
key, and its front block must fit the 1000-character
truncation budget every registered template is measured against; a value's
description, unit and range are the module input JSON's, hydrated onto the
interface's rows; the run controls' one description each is the framework's, beside
the wire signature they ride on (`_CONTROL_DOCS`); a ROW may state its own
words beside the slot it needs (`Input(EXTENT, desc=...)`) - the template's
judgment about this use, read in place of the slot's generic description. The
template-grammar lint refuses a DOC name, a controls= argument and a desc= on a
value input.

Runs are segments. `until_step` counts steps in the current segment and
`until_time` names an absolute model-clock time; the first limit reached or
the model's own end stops it. Each engine declares the controls it supports.
TELEMAC writes a restart file; GeoClaw forces a checkpoint at the selected
end. The journal's `stop` names the reason and the measured step and time
where known. An until-limited segment publishes its products and continuation
state, while only a segment reaching the model's end is a finished run.

The runtime declares no input of its own. A template carries, without restating
them, the inputs whoever reads them declares (`Workflow.seated`):
`h0`, `min_edge_length`, `maximum_area`, `num_cells`, `mesh_grade` and `mesh_max_edge_m` are the mesh ask's
(`H0`, `MIN_EDGE`, `MAXIMUM_AREA`, `NUM_CELLS`, `GRADE`, `MAX_EDGE` in `mesh/recipe.py`: each library's own
parameter under the library's name, a library default standing where the template states nothing), each seated only
where the ask names it, and the two sizing inputs carry no default - a template
that names one restates it with its own number or the run asks for it; `event_time` is the engine's - the workflow names it as its `moment` and the fill reads the moment under that name - read through the
engine's own coercion (required on the wire wherever a row reads a record, stated-only elsewhere; `none` states that the ask has no moment, so no source is asked for one and an unfilled record need refuses naming that need), and each module writes it into its deck in its own date
keywords, in UTC, with the meridian and latitude a solar clock reads taken off
the domain (`MOMENT` in a module's `FILLED_BY`; a stated keyword wins, no moment
writes none). The ice module tests its solar hour unfolded, so a dated ice run
stages the engine's thermal module with that hour folded (`authoring/solar.py`,
`Module.CODE_ON_HOST`), compiled as the host's user Fortran; `vertical_frame`
is the bed's, an `Input` stated on its type (`Slot.states`). A template's own
input of the same name wins and keeps its place. How many cores a solve is
partitioned across is no input of the body at all: it is the module's own
PARALLEL PROCESSORS keyword, stated on the call like any other, the carrier's
on a coupled run, and a count past the box's cores refuses by name.

## One lookup, one fill, one record

`Workflow.input(name)` is the ONE lookup: the template's own input, then one
the engine or a row's type declares, then - on an engine - the keyword the name
spells on whichever of the run's bodies carries it. A keyword keeps its
dictionary-backed row and is answered as an `Input` is (`Keyword`,
`telemac/modules/sheet.py`: its name, the one range that bounds it, the
module's accept rule). The `keywords={...}` container stays on the wire and the
two doors keep their own sets: BESIDE it a name is a declared input, INSIDE it
an engine keyword or composite. A name stated at the wrong door that the other
spells EXACTLY is moved to its own - a keyword stated beside the container goes
inside it, a declared input stated inside it comes out - and its verdict carries
a note saying so, which the refusal and a launched run's notes both say. Only an
exact spelling moves; anything else refuses at the door it was stated at.

ONE floor routes every name inside it across the run's bodies
(`keyword_floor`, `runtime/module.py`; each engine's `_floor` hands it its
`run_bodies(steering)`): a qualifier names its body alone, a bare name resolves
where exactly one body spells it and two refuse naming both, the partition
keyword and the carrier's `CARRIER_OWNED` family - a clock or grid the whole
run shares - resolve as the carrier's wherever they are spelled, and an unknown
module word refuses naming the bodies this run runs. On MODFLOW a qualifier may
also ADD the body it names where the carrier couples it (`gwt`/`gwe`: the run's
qualified names join `run_bodies`, and the carrier's composite creates the deck
the template did not state); on TELEMAC a body's presence is the template's
`coupling` declaration alone, and a qualifier naming outside it refuses. The floor returns the
carrier's values by identifier beside each coupled module's: the carrier's fill
last over the template, and a coupled module's compose through the carrier's
own coupling composite and merge onto the template's statement of that deck -
one run statement beats the template's value and never replaces the template's
statement of the body.

The fill (`runtime/fill.py`) answers every input in one loop and
leaves one `Verdict` each: the state, the value taken, and where it came from -
the origin (user, template, producer, derived; `Origin`, in the contracts) and
the source or producer that names it. A refusal names every held input once:
a reason several inputs share is said once, the place (the domain) answers
before every row that stands on it and refuses as its own input, and the rows
left waiting on a refused input are said together. A refused row's remedies
name each Case layer its slot's ingestion takes and, where the match can fill
it, leaving it unstated. A row is fetched or read and ingested
before it answers, and a row first read by a stage of the launch is stamped the
same way. A row handed a case layer by its handle - bare or as `{"layer": id}` -
is read at that layer's uri, and nothing judges a workflow's input before the
fill does: a direct run reaches it with its args as typed.

The fill produces every row a stage reads without the mesh (`named_rows(held)`: the domain, the named rows, the mesh ask's rows unless a mesh was supplied, the level, the inflow, a measurement's line, the rows a module fills from), and only a row asked near a placed point waits for the settle. `Workflow.judged` answers before any unstated row is fetched: `NO_SESSION` for an engine run with no session and, on TELEMAC, `TELEMAC_CONTINUATION_REFUSED` and `TELEMAC_SHEET_INCOMPLETE` judged from the deck's assertions and the stated keywords. The sheet stage writes the deck and runs the staged check before it asks the run gate, so a yes is followed by the box alone: the gate is the last stage of `prepare`, and `solve` begins at the box. Each half runs under the run's own domain and collectors (`Workflow._within`); the solve's are opened on what the deck's writing said, so the run's notes, outputs, choices, coverage and settings are one list across both halves. A launch that is not split (PEST++'s study) keeps its whole `launch`, which the skeleton's `solve` runs; its deck holds the fill alone. The run holds one tag from its first staging to dispatch: a re-plan re-stages into the same local directory and the same prefix, each emptied first, and a run that does not reach the box (the gate answered no, the staged check or completeness refusing, a raise before dispatch) removes both.

A row resolves in ONE order (pinned by `tests/runtime/test_resolution_order.py`):
what the caller supplied, then the row's one source - its producer, or the
match its need asks; a row declares one or neither - then, for a row that
declares neither, nothing answers and the run refuses by name, naming the form the shape is stated in
(`DATA_SLOT_UNSATISFIED`). A supplied layer a record slot reads is read
by the row of the fetch that produced it - the field map that row reads by - exactly
as the matched one; it is the caller's choice, so no reach test is put to it. A river domain's water surface (`banks`, the polygon
its reach is cut square from) may be handed the same way: it is used as it is,
the run's own fetch of it is not made, and the cut is unchanged. A need nothing measures refuses
(`DATA_NEED_UNMATCHED`) and is never drawn instead. A stated-only row nothing
supplied stops after the first rung with no verdict. A row stated `'none'` (the
word an `event_time` with no moment is stated in) is a stated absence: accepted
empty, nothing fetched, and its stage reads nothing measured - a TELEMAC river
run stating `level: 'none'` derives its outflow stage; one handed a gauge's
measured level holds its outflow there and, where its inflow section derives a
higher level, opens on the plane between the two along the walked line
(`INITIAL CONDITIONS 'SPECIAL'`, the engine's `USER_CONDIN_H` written from the
settle into the run's user Fortran). The keyword sheet has its
own three tiers: the engine's dictionary default, under the template's
statement, under the fill's.

An argument that is no declared input is refused by name
(`INPUT_UNNAMED`, with the nearest declared names), and a name inside the
container the module has no keyword for refuses naming the nearest spelling
(`KEYWORD_REFUSED`); the generated signature's `**` is how it reaches the fill.
What an accept rule has to say of the run - the engine's own check being out of
reach at the fill - rides a run that launches and never a failure's text.

Everything the run holds is keyed by NAME. A module that fills keywords from a
row reads it by the name of the row's type (`FILLED_BY = {"wave": ...}`), so no
other input of a template takes a type's name.

The run journal records ONE map, `inputs`: every keyword of the solved deck and
every input the fill answered, by name, each with its `value`, its `origin` and
its `source`; a keyword stated on a coupled body keeps the name it was stated
under beside the carrier's own. A supplied row's value is what the caller handed in; a matched
one holds none and names the source that answered. A stated-only input nobody
stated holds no verdict at all: it is not in the map. The map is the line's
only record of an input.

A run solves over exactly one `DOMAIN` row and one `BED` row; a record type
(`LEVEL`, `OBSERVE`) may be stated more than once, and a stage that reads one
by type reads the first. The `MESH` row is the engine's: every template of the
engine carries `mesh` without writing it, a supplied mesh is held to the kind
the engine states once and becomes the run's mesh in place of the build. Its
ingestion refuses one with no bed painted on it (`MESH_BED_UNPAINTED`) and one
whose own extent shares no ground with the run's domain
(`SUPPLIED_COVERAGE_MISMATCH`); the launch journals one note naming each input
the caller stated that only the mesh build reads, since it went unused.
A row's value that is a mapping naming no `layer` and no `source` is the value
itself - a drawn geometry is taken whole.

`WEATHER`, `RAIN` and `WAVE` are ingested as WHAT WAS MEASURED, in words no
engine owns. The weather is one station - the nearest whose record brackets the
run's window, ranked from the point the row names or else the middle of the
domain - with a series per quantity its source maps (`air_temperature`, `dew_point`,
`relative_humidity`, `wind_speed`, `wind_from`, `solar_radiation`, `pressure`,
`cloud_cover`, `rain`, each in the unit its member states, a sky-cover code through
a cited table) and the reason beside any it is short of; vapour pressure, relative
humidity and dew point are closed from whichever of the last two the source maps;
a quantity a source does not map is one it does not report, and the engine reads
its own constant for it; the rain is the depth per interval at the record's own
cadence - the median gap between its stamps - and a gap of one and a half
cadences or more is a hole the slot refuses, naming the stamps either side; the
sea state is a height, a period and the bearing the waves come
from. The engine keeps only its reading of them: which quantities its modules
read, the mnemonic or keyword each becomes, the one clock its table is written
on, and the refusal by name of a column it reads that the station is short of.

`CLOUD` is the same ingestion held to one quantity: the cloud cover over the domain, a series in octas on the
run's clock, from its own need of the class `cloud cover`. A template whose engine reads cloud (the water
temperature and ice cover templates) declares `cloud = Input(CLOUD).find("cloud cover")` and hands it to the
atmosphere (`Atmosphere(observed="weather", cloud_octas="cloud")`); the atmosphere reads that series at every
instant of the station record's clock, and the station's own cloud column stands only where no cloud record is
handed. The match ranks `noaa.goes.abi_l2_acmc` first (a gridded row inside its sector) and ASOS sky cover next,
through the one walk every need shares. GOES states cloud as 8 times the cloudy-pixel fraction of the ABI Clear Sky
Mask (ABI-L2-ACMC, 2 km) in the 5 x 5 pixel box (10 km at nadir) around the point, unrounded, counting only
pixels of data quality 0 with a valid mask (the Cloud Cover Layers product is not used: its
guide gives its quality flag no meaning beyond good, degraded and bad, and over Des Moines its bad flag covered
every clear hour); the counts of the other pixels stay on the record,
and a box with no counted pixel has no cloud reading, never a clear one. The satellite is the one whose projection is
centred nearer the point (GOES-19 at 75 W, GOES-18 at 137 W) and a window before its bucket's first hour refuses. ASOS
sky cover is the fallback: each category reads as the midpoint of the ASOS User's Guide Table 3 percent-of-sky
range in octas with half the range as `cloud_cover_accuracy`, a code outside the table (SKC, NCD, NSC, VV) gives no cloud reading at its hour, counted on the run
by member under `READINGS_UNTABLED` (the record and its other quantities stand; a window with no cloud reading at all
refuses the cloud need by name), and the run states `CLOUD_COVER_FROM_ASOS` (the swap, and the ceilometer's 12,000 ft limit).
No GOES and no ASOS refuses `DATA_NEED_UNMATCHED`.

`.find` names a CLASS of the coverage vocabulary, never a fetcher; `geometry=`
is which SHAPE of that class is asked for, a filter on the match, never a
conversion. A slot whose ingestion reads one shape states it once (`reads=`):
the weather reads station points and the rain a record, so a gridded product
serving the same class is excluded before it is fetched. The match (`runtime/match.py`) filters the rows on
class and place, holds a series source to the run's window, hands the survivors to the ranker
(`docs/design/sdk.md`), which reads the cell
against the mesh (a row that states no cell ranks after every row that does).
Where the record names an item spacing column with `items.resolution_m_field`,
the finest published cell among the intersecting tiles is the mosaic cell used
for ranking and shown in the choice. If any tile lacks a usable spacing, the
collection declaration stands. The remaining facts are
recency and the native datum. The probe calls the survivors in rank order. A
survivor whose answer holds nothing - a call that raised, or a vector layer the
slot's ingestion finds carrying zero features - is dropped and the next ranked
row takes its turn, in the one walk every need shares (`fill.py::_probe`). A survivor whose server failed upstream
(a retryable error, an NHD MapServer 504) is passed over the same way and the run note names its failure; the walk
ranks again past the SOURCE_LIST_ROWS rows a list shows until every survivor was asked. A source the run names, a refusal of
the ask itself, and every survivor failing upstream (the first failure is raised) still refuse. The walk is
the harness's to take: it registers it at import (`register_rank_pick`), and with none
registered a row the run leaves unstated refuses `DATA_SOURCE_UNSTATED` naming the ranked
sources as its remedies, and a named source that held nothing refuses naming the rest
(`docs/design/sdk.md`); the
run note names the rows that held nothing and the one that filled the slot, and
when every askable row held nothing the single `DATA_NEED_UNMATCHED` refusal
names each row and what it returned. Internal rows a slot asks beside itself are
not model declarations and never enter the case script's input choices; their
fetches still read through the case lock. An aside may take a ranked source when
its parent is permitted to match, including when the parent names its own source.
A refusal of the ask itself (a malformed
value) is not an empty answer and stops the walk. A domain the run's own search found is cut to the box it was searched in (the stated point reached the row's `span_km`), so a national river-area polygon becomes the reach asked about (the call states the reach as `reach_length_km`, greater than 0, and the template's `span_km` is its default); a domain handed in is never cut, and a search with no water inside its box held nothing. A domain seed that arrived with no kind of its own (a bare pair, not a typed pick) is first asked the mapped water surface around it through the same match (`fill.py::_kind_of_the_water_under`); standing inside an NHD StreamRiver area (FType 460) makes it a place on a flowline, so the domain is the reach walked `span_km` DOWNSTREAM from the seed and cut square at its two ends, not every river area in the box. A seed in no StreamRiver area is then asked the waterbody under it through the same match (`usgs.nhdplus_hr.nhdwaterbody.at_seed`); standing inside an NHD LakePond or Reservoir makes it a lake run, whose domain is that waterbody (a reservoir on a river - Allatoona on the Etowah - is a lake run too, since NHD maps its pool as the waterbody and not as the river's water). A seed in a canal, a harbour or an estuary, or on water nothing maps, is matched as it came; a typed pick and a template's own `kind` are read and nothing is asked. A river run whose reach nobody states (no `reach_length_km` on the call and no `span_km` on the template - `telemac3d_stratified_flow`, which seats `reach_length_km` for this) never takes NLDI's own default walk: the run refuses `REACH_LENGTH_UNSTATED` naming it and what it controls (`fill.py::_reach_length_unstated`), in AUTO or not. The window comes off `event_time`, which the engine declares,
and the frame off `vertical_frame`, which the bed declares, so a template states
neither.

`of=` is WHAT of the class a row asks for, and it is read one of two ways. Where
some row of the class states that word as the quantity its source publishes
(`quantity` in the fetcher's `record.yaml`, read where the row is
loaded), the match keeps only the rows publishing it: the three CONUS aquifer
rasters share "aquifer property", so `find(data_class="aquifer property",
of="aquifer_transmissivity")` takes the transmissivity grid and drops the
thickness and the recharge by name. Anywhere else `of` is a COLUMN word - the
published variable a record carries (`of="TEMPERATURE"` on a water quality
sample) or the feature a hydrography source publishes - and a row with no word
for it in its `vocabulary` leaves the list. A word neither reading finds refuses
`DATA_NEED_UNMATCHED` naming it.

## Fetched fields - the field map and the one reader

A fetch keeps every field its source returned under the source's own name and
adds only what it produces. The vector writer (`_router/executors/vector_fgb.py`,
`apply_ingest_transforms`) flattens each record - a nested object to dotted names,
a list to JSON text - and writes the hook's `produced` dict beside it; a produced
name the record already carries refuses `<PREFIX>_FIELD_COLLISION`, the source's
field keeping its name. A source whose request and body are declared in its
`record.yaml` under `access` (no hook) keeps the service's record the same way: a GeoJSON
feature's own properties, a CSV row as sent, an ArcGIS record whole, and
`ingest.body.produced` names the few values the feature states outside its
properties (USGS's `id`, `depth_km`, the origin and update instants as ISO text); a
request asks the service for every field (`outFields=*`) wherever the service
allows. A series
gathered per station (NWIS, CO-OPS, Great Lakes, USBR RISE, NDBC, NWS forecast, GTSM)
is JSON text of the source's own reading objects, every key kept; a gap the source
writes as a sentinel is null in the reading. The record-and-table sources follow the
same rule: OSM elements keep every tag they carry (`osmnx`'s node and member lists,
which build the geometry, excepted), a source that joins two lists (HANS) keeps each
record whole under its own prefix (`alert.`, `us_volcano.`), one whose mirrors
spell the names in different case (NHD) keeps them in one (lower), and a
declaration list with no geometry (OpenFEMA) is a table, its county aggregation an
operation over it. Code that reads a source by a field of its own (the GeoClaw Storm
reads IBTrACS's `ISO_TIME`, `USA_RMW`, `USA_ROCI`; the domain reads NHD's `ftype`) reads
that field raw.

Code reads a record by MEMBERS, never by a literal field name. A source states its
`fields:` under `access` in its `record.yaml` (`Member`, `contracts/trid3nt_contracts/coverage.py`):
each member is the record's own `field` (a dotted name reads a nested one), a
`field` read through a `table` of its codes, a `constant`, or an accuracy rule
(`absolute`, `relative`: the larger of the two, the relative one a fraction of the
value read); every form but a plain field carries the `cite` it was read from, and
every numeric member states its `unit`, literal or `{field: ...}` off the record.
The vocabulary is closed (`MEMBERS`): `value`, `series`, `time`, `above`,
`above_accuracy`, `accuracy`, what reported (`site`, `site_name`), what the value is
(`quantity`) and is counted from (`datum`), a well's `depth`, the sea state's
`height`, `period`, `from_direction`, each naming the window it is reported over, and
the air's `air_temperature`, `dew_point`, `relative_humidity`, `wind_speed`,
`wind_from`, `solar_radiation`, `pressure`, `cloud_cover` (with `cloud_cover_accuracy`) and `rain`. A
window member holding JSON names the reading's keys (`time_key`, `value_key`). A coverage row
restates only the members that differ for its class and, once loaded, carries its
source's map with its own over it.

The one reader is `trid3nt/inputs/fields.py`: `records(layer, fields,
source=)` gives one `Record` per feature, `rec.value` / `rec.accuracy` as a
`Measured` (number, unit), `rec.time` as written, `rec.raw[...]` every field
untouched. A member the source does not map refuses `FIELD_UNMAPPED`, a mapped
field empty on the record `FIELD_EMPTY`, a code the table holds no row for
`FIELD_UNTABLED` - each naming the source, the member and the record's site. The
fill hands a record slot the matched row's map and its source (`fields=`,
`producer=`); observation, rain and wave read their members through it, and
every observation carries its reading's `accuracy` and, where a gauge zero lifts it, the zero's
`above_accuracy` (`Observation.accuracy`, `zero_accuracy`: the number and its cite, or the refusal code saying why
none is, and the widest the source cites elsewhere) - a missing accuracy never refuses the read. A source maps no member it does not report: an unmapped `site` is no site, never a
guessed field. A layer no registered source produced reads by its ingestion's stated
convention (observation: `value` and `time_series_csv` in the record's `unit`, and
`site_id`, `site_name`, `quantity`, `vertical_datum`, `depth`; rain: `times` and
`precip_mm`; weather: `station`, `time` and a column per quantity named as the weather
names it, `air_temp_c` ... `rain_mm`, in its unit); the
bed reads a fetched layer's `value` member through `produced_by`, the producer the
uri registry recorded.

## The alignment - one record onto a reader's clock

A measured record reaches the runtime as a `Series`: instants on the run's own
clock, values, and the unit they were measured in, frozen. Moving one onto the
clock a reader reads it on is `inputs/series.py::align`, and it is the only
place a record moves:

```python
found = align(record, onto=step_s, quantity=RATE, units="m3/s",
              max_gap_s=21_600.0, opening_at=start_s)
```

Four rules decide every call:

- THE QUANTITY CLASS PICKS THE METHOD, and the class rides on the row rather
  than being stated by an author: `quantity_class(coverage.data_class)` reads it
  off the source that answered, and a slot's role is the fallback where no row
  states one. A RATE moves conservatively (the time-weighted interval mean, so
  the total it reports is the total it keeps), a STATE interpolates between the
  two rows bracketing the instant - the engine's own reading of its own table -
  and a CATEGORICAL value moves to its nearest neighbour and nowhere else,
  class labels having no average and no slope.
- A CLOCK NO COARSER THAN THE RECORD ASKS FOR NOTHING THE RECORD DOES NOT
  ALREADY ANSWER, so the record stands exactly as measured.
- A HOLE WIDER THAN THE BOUND REFUSES, typed. Within-cadence interpolation is
  refinement; bridging a hole in the record is invention. The bound defaults to
  three native intervals, and a caller who means to admit a hole states one.
- WHAT WAS DONE COMES BACK AS A STAMP ("1h->90min conservative", "converted
  mm/h->mm/day", "native 1h kept"), so a manufactured value is distinguishable
  from an observed one.

Unit conversion rides an EXPLICIT table in `inputs/temporal.py`, not
a units engine: a conversion nobody declared is one nobody can check, and a
cross-dimension request refuses rather than guessing.

Four callers, and no fifth: the atmosphere composite holding each column of a
station's record to the gap one day's cycle survives, the observation coercion reading a gauge in the unit its
slot reads, the model-vs-observation pairing reading the model AT the moment the
gauge reported, and the liquid-boundaries author writing a window at the
engine's own time step.


## The vertical frame

A run counts every elevation it ingests from ONE zero: `vertical_frame`,
which the bed's type declares beside its row, NAVD88 by default, never a
row a question writes; the level and every matched need read the bed's. The two ELEVATION slots - the bed under the water and the level
over it - are read on it. A depth-below-datum raster is converted visibly with `to_elevation`, preserving its datum. A bed on another frame is moved visibly with `to_datum`
before ingestion. A level on another frame reaches it through a shift somebody
MEASURED, in one order: the shift the source
publishes about itself (a district's project datum is stated in the
survey's own metadata, and no service serves it), else the offset
`to_datum` measures (`inputs/datum_offset.py`), between
the two frames and at a point the OWING SOURCE has data at: the point of
that source's own footprint nearest the question's seed, the seed itself
where it lies inside that footprint, never a box's centre or a polygon's
centroid. One point stands for the whole source, because a datum relation
is a shift and not a field, and the layer's note states WHICH point it was
measured at and by whom. The run journals the measurement. A pair nothing measures
refuses naming BOTH frames rather than laying one over the other, and a
footprint the service reaches nowhere refuses naming the point. A
refusal that is coverage - no region stands over the point, VDatum's
grids leave a gap, VDatum refuses the pairing - also names the frame
pairs the local grids convert AT that point, so a run can state a
frame whose offset is measured; nothing states it for the run, and a
template names no fallback frame order.

Three answers, in this order. The same frame asked on both sides is one
zero and answers offset 0.0 with no call. A pair of NGVD29, NAVD88 and
EGM2008 is answered from the local PROJ grids where they cover the
point. Every other pair goes to NOAA VDatum - and a geodetic-by-tidal
pair VDatum refuses (its Alaska tidal grids, a pairing it will not
serve) falls to the STATION TIE: the nearest CO-OPS water-level station
within 500 km publishing BOTH NAVD88 and the tidal frame, composed with
the grids' step to NAVD88, the station's id, name and distance riding
the record's provenance. The tie is resolved before the cache key, so a
refused ask and a tied one never share an entry; where the search finds
no pair, the refusal names the stations checked - or that none stand in
reach - and the approximation it will not take (MSL standing in for the
geoid with the station's tidal height above MSL), because a run never
takes that silently and the fetch does not take it at all. The tie
itself is `noaa.coops.datums`, a record row over the same CO-OPS
metadata, which refuses rather than answer with half the pair.

## Degrading between sources

A row declares no fallback of its own. The MATCH ranks every source that
states coverage for the class here and the probe calls them in that order,
dropping one that held nothing and writing the substitution on the run's
own journal; when none of them answered, the row refuses typed.

A land surface is never a bed. ETOPO 2022's bathymetry row asks it for the sea floor
alone (`surface: sea_floor`, the cells at or below the relief's zero), so over an inland
river or lake with no channel survey it holds nothing and the bed refuses by name rather
than painting the valley ground around the water as its bottom. Asked by name for its
relief (GeoClaw's deep rung), it still answers land and sea floor in one surface.

## Continuing a run - an input, not a derivation

A run that carries another on NAMES the file it picks up from, as a keyword on the module whose engine restarts: TELEMAC's
`PREVIOUS_COMPUTATION_FILE` holds the URI of the previous run's result file, GeoClaw's `CLAW_RESTART_FILE` the URI of one
checkpoint file (`fort.chkNNNNN`, `fort.chkaaaaa` or `fort.chkbbbbb`) in the previous run's folder of the runs bucket. The
workflow takes the keyword off the floor, stages the file in the run directory and states the engine's own keywords with the
staged name; the journal says which file was continued. Changing a value and running again is simply a new call with that value.

GeoClaw restarts only from a checkpoint a run wrote because it stated `CLAW_CHECKPT_STYLE` (the worker then uploads
`fort.chk*`, `fort.tck*` and the `.data` set beside the products). The named run must be a GeoClaw run (its folder holds
`geoclaw_metrics.json`) that ended at the checkpoint's instant, since the engine appends to the gauge records and the fixed-grid
records, which are staged with the checkpoint; the new set is held to the previous run's wherever the engine restores from the
checkpoint (grid, ratios, clock, bed, seafloor motion, constants, storm) and the final time, output times and checkpoints may
change. Each refusal is typed (`GEOCLAW_RESTART_*`). The fixed-grid maxima are restored from the checkpoint, so a continued run's
`fgmax` covers the whole history. A restart prints no initial-mass line, so the worker demands one only of a run whose claw.data
states `restart` false.

A failure NAMES why. Every typed step failure carries a code and a sentence, and
an exception that stringifies to nothing is named by its type (`said`) rather
than reaching the envelope as an empty message; the emitter refuses to mark a
step failed without both. A run that stops in silence leaves the reader a red
card and nothing to act on, which is the fault the refusal exists to make
impossible.

## The emission contract - one page

PRODUCERS DECLARE PRODUCTS; EMISSION PERFORMS THEM; NOTHING ELSE MAY PUBLISH.
That is the whole contract, and the rest of this section is what each clause
costs.

**A producer declares a QUANTITY, and presentation is declared where the DATA
is.** A step that computed a depth field says `flood_depth`; a fetcher carries a
`output.style` under `access` in its own `record.yaml`; a solved output derives its row from the
manifest entry's kind, quantity and units. There are no preset NAMES, so there
is no table a quantity can be missing from and nothing to drift between.

**One family, four kinds.** `trid3nt/render/presets.py` holds the four
renderer shapes (continuous raster, classed, reference, mesh) and everything a
quantity contributes is a PARAMETER of one of them. It resolves a row plus a
raster into a concrete scale, into the sentence the legend says about it, and
into the `.qml` the map loads. The data-driven rescale LOGIC is code and stays
code (reading band statistics is not a declaration); the POLICY is declared.
`render/publish.py` keeps only the two FILE guards - an embedded palette and
an RGB(A) composite - because those are facts about the file, not about the
style, and each is a way a ramp would corrupt an already-painted image.

**Scale vocabulary, one schema.** `policy` (data | fixed), `range`, `transform`
(linear | log | sqrt | percentile), `clip`. It arrives from the declared row or
from `restyle_layer`'s arguments; the later one overrides the earlier field by
field, every override is labelled, and the data underneath never changes.

**`policy: data` is the default for model output**, because a hardcoded scale
makes an output less informative the moment a run leaves the range somebody
guessed. Two boundaries make it honest rather than merely nicer:

- the SCOPE of "data" is the RUN, never the frame. The range is computed once over
  the whole time axis and every frame and legend uses that one range. Per-frame
  scoping is what made the same colour mean different values in successive
  animation frames;
- a COMPARISON set shares ONE range - before/after, coarse-versus-refined,
  calibration iterations - because those layers are read against each other.

Fixed ranges remain for domain-standard bounded quantities (a probability, a PGA
in g, a temperature in K). LEGENDS ALWAYS STATE WHICH POLICY RAN AND OVER WHAT
RANGE, because the colours cannot.

**Presentation is DISPLAY STATE.** Restyling recomputes nothing and changes no
number, so all of it is available after the fact: `restyle_layer` re-paints,
RENAMES, rescales or HIDES an already-published layer, and takes several layer
ids plus `shared_scale` for an honest comparison. A `title` renames the layer
where the reader meets it: the new name rides the layer row the canvas is
rebuilt from, so the map, the case and the agent call it one thing. `hide=True`
is the un-emit and `hide=False` puts the layer back. It deliberately cannot
CREATE a layer - a uri nothing published is a typed refusal.

**Charts read the same vocabulary.** A chart's axis title and a layer's legend
take their units from one place, so the picture and the map cannot disagree about
what a field is measured in. What the field is CALLED is the layer's own name -
stated once, on the row, never a second time beside the colours.

**Coherence.** A published raster's maximum and the run's headline scalar for the
same quantity agree within a stated tolerance, and the resolved range CONTAINS the
headline - otherwise the caption states the gap. A number in prose that the
picture cannot show is the dishonest case this pins.

## Cores - two settings

`LOCAL_CORES` bounds the daemon's own work (the mesh build child's affinity and thread variables); its range is 1 to this box's
cores and its default all of them. `CONTAINER_CORES` is each solver container's docker CPU limit (`--cpus`, never below the
partition the run states) and the default of the engine's parallel keyword when a run states none: TELEMAC `PARALLEL PROCESSORS`
(left serial under a direct solver), GeoClaw `geoclaw_bouss` `cores` (shared across its `threads`), the PEST++ agents a study
runs its trials on; MODFLOW and shallow-water
GeoClaw have no parallel form and take the limit only. Its range is 1 to the docker host's cores (`docker info`, read once) and
its default all but one when the docker host is this box, all when it is not. A stated keyword wins and is held to the docker
host's cores; the run notes say `CONTAINER_CORES` when the default was taken. One module, `solver/cores.py`, reads both hosts.

## The solve wait - no clock, the engine's own step, a stop keeps what was written

The wait on a solve has no time limit: it ends when the container exits or the user stops it. The Sim card shows the engine's own latest step, the wall time on that step and the
wall time since dispatch, and estimates nothing - no percent, no remaining time, no threshold.

Each engine DECLARES a pure parser from one stdout line (and the run's staged sheet) to the named parts of
the step that line states, on its `LocalSolverSpec.progress` (`<engine>/progress.py`). The daemon follows the
solve's stdout file, keeps the latest text of each part, and sends `step`, `step_seconds` and
`elapsed_seconds` on the `solve-progress` envelope. A total comes only from the run's own deck: TELEMAC
`step i of N` under a fixed step when the deck states NUMBER OF TIME STEPS, else the simulated time against
DURATION; MODFLOW `stress period p of P, step s of S` from TDIS (no S where an ATS file adapts the step);
GeoClaw `t = x s of T s` and `frame k of K` from CLAW_TFINAL and the fgout grid's frame count.

A stop is `solver.cancel(run_id, force=False, reason=...)`, one function in two strengths, and it returns
`Cancelled(run_id, reason, strength)`. Graceful is `docker stop --time GRACEFUL_STOP_S` (20 s): SIGTERM reaches the worker
(PID 1), whose handler asks its engine the way that engine can be asked and writes `stopped` into its metrics, then
waits for the engine to leave. TELEMAC's stepped arm (one core, uncoupled) ends its time loop between steps on a
`trid3nt.stop` file and closes its results. The TELEMAC-2D launcher receives SIGUSR1 on ready solver ranks. The 2D
time loop agrees across ranks at the step boundary, writes a final results frame, and exits through the launcher's
normal result collection, including when 2D drives a coupled module. MASCARET and the standalone TELEMAC-3D,
TOMAWAC and ARTEMIS launchers receive SIGTERM on their engine processes;
GeoClaw a `STOP` file in the run directory, which it honours at the end of a coarse step by writing a checkpoint (a deck
whose coarse step outlasts the grace is killed), removed after the child exits; PEST++ a `pest.stp` holding `1` in the manager's directory, removed after, with the agents asked to leave once
the manager has; MODFLOW, SWMM and EPANET SIGTERM to the engine, which has no stop of its own; Pelicun, which assesses in
the worker's own process, ends the assessment itself with `PELICUN_STOPPED`. A worker still up at the grace is killed by
docker, and `force=True` is `docker kill` at once; either reads `forced`, which `completion.json` carries as `cancel_strength`
beside `cancel_reason`. A stop ends the wait as `SolveStopped` (a cancellation) once the supervisor has uploaded what the run wrote.
The engine's `solve` hands it to `Workflow.stopped`, which publishes through the same `publish_outputs` with
`partial=` set, so every layer and chart carries the reason the run stopped,
and the journal records that reason and its location. A run whose output cannot be read honestly
publishes nothing and says why on the record; either way the launch ends as the stop.

The wait sits in the process that solves: the chat's script child, or an SDK run's runner child (`trid3nt/workspace/runner.py`).
A process asked to stop for a reason other than the user's names it first (`solver.ask_cancel(reason, force=)`), so the
container its cancelled wait stops records that reason and strength: an SDK run's `c.runs.cancel`, its
`time_limit` (`SCRIPT_TIME_BUDGET`) and a lapsed ephemeral waiter (`ephemeral_lapsed`) all end this way. An
interrupt of an SDK caller stops its waiting on the runner, never the wait on the container (`docs/design/sdk.md`, The runner).

## Green-Ampt infiltration - the soil row and the conductivity it hands

`telemac_rain_on_soil` is the rain-on-grid catchment with TELEMAC-2D's RAINFALL-RUNOFF MODEL 3. Its
SOIL row declares four SoilGrids links over one area at the declared 0-5 cm depth and mean statistic.
The sand link consumes the silt, clay and organic-carbon links through `green_ampt_parameters`.
The soil slot reads the resulting named parameter bundle. The routine uses the USDA texture classes
and the existing Rawls, Brakensiek and Miller parameters. For silt it uses the Saxton and Rawls
pedotransfer equations with measured organic carbon.

WHICH CONDUCTIVITY. The engine's `runoff_greenampt.f` reads one value per node from FORMATTED DATA
FILE 2 in mm/h and uses it as `FCAPA = KS (1 + (HF + CC)(THETAS - THETAI) / F)`: the conductivity of
the Green-Ampt rate equation, which is Rawls et al.'s (1983) Eq. 1 K and which that paper takes as half
the saturated conductivity (Eq. 6, after Bouwer). The node therefore carries the soil's GREEN-AMPT K
(about Ks/2), not Ks, though the routine calls it the saturated soil's; cm/h is written as mm/h (x 10).
It is the soil's value at the cell under the node, and a node the soil states none under refuses.

SUCTION, SATURATED WATER CONTENT and INITIAL WATER CONTENT are single keywords the routine reads once over
the domain, and the module declares them `ASKED` of the soil row (`T2D.ASKED`): unstated, the person states
them. Before the sheet stage the launch runs `review.py::ask_unstated`, which takes SUCTION and
SATURATED WATER CONTENT at the soil's value, warned as "derived from soil" (the mean over the mesh, each node
weighted by a third of the area of every triangle it holds, of the wetting-front suction - cm read as m - and
of the EFFECTIVE porosity, since Eq. 1's available porosity is effective porosity minus the initial content),
and leaves INITIAL WATER CONTENT, which has no offer (nothing measures antecedent moisture), to refuse by name where
the deck reads it. A taken value stays derived (`FILLED_BY` "soil", origin derived on the deck); a stated keyword
wins and is never offered, and a different value is stated in `case.py`. Contents outside
0 <= initial <= saturated <= 1 refuse. The engine's own defaults (0.2 m, 0.5, 0.0) are never started from.

A measured storm compiles the routine OF THE DECK'S MODEL with the block-hyetograph branch
(`authoring/storm.py`: `runoff_greenampt.f` under model 3, `runoff_scs_cn.f` otherwise, each the
engine's v9.0.0 source with RAINDEF=3 and no other change). Roughness is Manning n off the same
land-cover table `telemac_rain_on_grid` reads. The table is keyed by the classification the land-cover layer states (its units stamp, set by its source): an NLCD layer maps, any other classification or none refuses by name. A node on an NLCD class the table has no row for (nodata, 12, 32, 73, 74) refuses by code and node count, `TELEMAC_LANDCOVER_CLASS_UNSTATED`, unless the run states the row as `unmapped=(n, label)` on the `green_ampt` (or `infiltration`) statement, which the run notes carry as the run's own and which rates the outlet the same way it writes the deck. Each row is `(Manning n, label)` and its n is a cited value, in the comment on the row. `telemac_rain_on_grid` takes its curve number per node from the GCN250 'average' (ARC II, Jaafar et al. 2019) layer its `curve_numbers` row fetches as CN2, the engine converting for `antecedent_moisture`; the layer's units stamp names the product, so a dry (ARC I) or wet (ARC III) layer refuses by name, a node GCN250 has no value under (nodata 255) refuses by count, and `uniform_cn` replaces the field.

Rain is one input: a precipitation find, a clocked `Series`, `Rain.every` with its
step in seconds, or `DesignStorm` with a required rate in mm/day and optional duration
in hours. JSON callers may state the rate and hours in a mapping, or `values` and `step_s` together. A bare list refuses for its step. An unstated duration leaves TELEMAC's
native duration. RAINFALL-RUNOFF MODEL 2 (Horton) cannot read a measured series and
refuses it by name; it accepts a constant design storm.

## MODFLOW - a sheet over the accepted mesh

The engine's own page - the simulation, the three module wrappers, the
coupling, the publish transform and the worker - is `docs/design/modflow.md`;
this section is the workflows-runtime view.

A MODFLOW run is the GWF module's sheet solved on a mesh the shared front built
or the caller supplied (`engines/modflow/workflow.py`). `prepare` and `solve` run one
order: the mesh, the sheet filled under its one review - each fill writes the
simulation, runs mf6's own validate over it and stages it with the staged check
(`authoring/staged_check.py`) into the run's one tag - the solve on the box, and
the publish.

THE DISV IS THE ACCEPTED MESH'S. The vertices and cells are the mesh's own
display face; the sheet states the layering (`DISV_NLAY`, `DISV_TOP`,
`DISV_BOTM`) and no sheet may state the mesh's tables. An unstated top is the
mean of each cell's painted bed, and a cell touching a node the bed does not
paint refuses. The file is written once per mesh and layering and staged beside
the files that name it (`authoring/mesh_files.py`).

A RASTER IS READ ONTO THE MODEL'S FRAME at the sampler (`authoring/griddata.py`):
each cell takes the raster's value at its centre, and the unit the raster
publishes (`LayerURI.units`, which the fetcher's `normalize.units` stamps) is
converted through the declared unit table onto `DISV_LENGTH_UNITS` and
`TDIS_TIME_UNITS` by the dimension the keyword or stress column states. A
raster publishing no unit, a frame stating none, a unit of another dimension and
a cell the raster measures nothing at each refuse by name. A stated number is
already in the model's units and holds at every cell.

THE AQUIFER IS A COERCION of the GWF wrapper (`modules/gwf.py`):
`Aquifer(thickness | saturated_thickness, water_table_depth, conductivity |
transmissivity [, layers])` states an aquifer as cell expressions against the
accepted mesh - the bottom a thickness below the top, or a saturated thickness
below the water table (the published saturated thickness runs down from the
water table, so it is never read from the land surface), the starting head a
water-table depth below the top, the conductivity stated or the transmissivity
over the thickness - every argument required, exactly one of each pair, and a
thickness at or under zero refused. `layers` (an integer from 1, unstated one)
splits the saturated thickness under the water table into that many equal layers: K is the same in
each, only layer 1 is convertible (unconfined) and layers below it are
confined. The stress composites
(`Recharge`, `Drains`, `GeneralHead`, `ConstantHead`, `Wells`) place a geometry
on the cells (`authoring/stress.py`) and state their package's period data.

THE PUBLISH is the runtime's `publish_reads` over the engine's own reading of a
solved run (`modules/outputs.py`): every output the output control saved is one
temporal mesh layer per model layer, each a dataset group of its own CF-UGRID
file of the accepted mesh valued per cell (`modules/ugrid.py`), timed in seconds
since the run's reference instant. A series at a measured well is checked
against the reading in the reading's own quantity, in the model's length unit,
at the saved time nearest the moment it was sampled: a depth below the land
surface against the cell's top less its head, an elevation against the head on
the run's own vertical frame (`vertical_frame`, carried on the run's handle). A
reading on another frame, of another quantity, or stated as a number standing at
no site refuses by name.

A COUPLED RUN's fill composes the transport body through the GWF wrapper's
`Transport` composite (`modules/gwf.py`), and the staged run's manifest takes
the coupled body's module word as its `module` - transport answers, flow is its
machinery. The publish walks both models' output rows: the carrier's read off
the run's own module, a coupled body's tagged with its own word, each body
reading its filerecord from its own slots over the carrier's sheet (the clock
and units the simulation owns are one for both models). The engine page
(`docs/design/modflow.md`) holds the coupling itself.

## PEST++ - a study engine

PEST++ is an engine whose trials run a model the study directory carries. A study template takes a
`RUN` row - a finished run of this case, named by its run id or a handle the case shows for one of its
layers (`inputs/run.py`) - and stands where that run was solved: the run's mesh box is the place every
later row is matched at, and a row supplied beside it is adopted as a domain row's would be. The
record of a study is the record of the run its best parameters made: an ordinary run of the engine the
study ran its model on (`Workflow.recorded_engine`), carrying a `study` entry that names the study and
its method and keeps its last ensemble (ies) or its parameters at each iteration (glm). The dictionary, the staging, the worker, the output table and the MODFLOW template
are `docs/design/pestpp.md`.

## Mesh

The mesh is a stated() row: AUTHORED (the person's own mesh, which the builder
replaces when unstated) or
GENERATED by the shared front in `mesh/`, which knows no engine. The mesh
ask carries the mesher, the extent, the constructor's own `build` parameters and the mesh's own
operations (`mesh_op`), validated against the chosen mesher's namespaces. A
mesh of another species (a structured grid, a node-link network) is a typed
refusal, never a silent conversion.

GeoClaw has no mesh; its grid is a RECIPE on the same front. The `claw_grid`
mesher (`mesh/meshers/claw_grid.py`) takes the lon/lat level-1 box, Clawpack's
`num_cells` (the level-1 cell counts along longitude and latitude, no value that fits an extent, so the run states
it) and the integer `refinement_ratios` as build
parameters (one list for x, y and t), and `flagregion` ops, each one Clawpack
FlagRegion over a lon/lat rectangle or a ruled rectangle (`ruled`: Clawpack's RuledRectangle fields `ixy`, `s`, `lower`, `upper`, `method` and the `filename` it is written to by RuledRectangle.write, the record's `spatial_region_type` 2; cell counts use its polygon). It builds the level-1 lattice; its finest
cell (metres and arc-seconds) and the cells each level is forced and allowed
by the flagregions ride the run gate as warnings, with a wall-time
estimate per simulated hour, worded "up to about N min" as an upper bound (every cell the regions allow refined at every step; the run flags fewer) with its measured basis; the run gate states the
run's total (that rate times the stated `CLAW_TFINAL`) as a
read-only row off the same probe fact; no budget is enforced, the cell counts being the
user's lever. Refinement is stated as flagregions only:
old-style `REGION_REGIONS` refuses by name pointing at `FLAGREGION_FLAGREGIONS`. A
flagregion level above the levels the ratios give refuses by name. Authoring
(`engines/geoclaw/authoring/grid.py`) lands the accepted grid on `CLAW_LOWER`,
`CLAW_UPPER`, `CLAW_NUM_CELLS`, `AMR_AMR_LEVELS_MAX`, `AMR_REFINEMENT_RATIOS_X/Y/T`
and `FLAGREGION_FLAGREGIONS`, and a template stating any of them beside the recipe
refuses by name. A run may state `FLAGREGION_FLAGREGIONS` itself, in the engine's record shape (name, minlevel, maxlevel, t1, t2, then type 1 and a box `[x1, x2, y1, y2]` or type 2 and a ruled rectangle's fields): its records replace the recipe's flagregion ops and are built and checked as they are; a record of another shape refuses (`GEOCLAW_FLAGREGION_RECORD`). A flagregion op that states `with_rupture` ends at the run's stated
rupture when that is later than its own `t2` (a static rupture's last dtopo instant, a kinematic
one's largest rupture_time + rise_time), computed once the finite-fault record is fetched; a run
that restates the op without it keeps its window, and a run stating no rupture keeps `t2`. The
template states `RISE_SHAPE` ('quadratic'), which a kinematic Fault or FiniteFault naming no
`rise_shape` takes. A topofile header is checked against the level-1 box
and its one level-1 cell margin by its node extent: each file reaches half its own
cell past its outermost nodes (cell-centre against corner registration) and no further,
and a set that falls short refuses `GEOCLAW_TOPO_COVERAGE` naming the shortfall in
degrees and in cells. No percent of the area is tolerated. The level-1 cell is stated in metres along a meridian and fitted to a
whole number of cells over the box, the card saying when the fit moved it; one
refinement-ratio list applies to x, y and t.

The engine's exit verdict (`classify_exit`) reads the worker's metrics: a run whose
`Total mass at initial time` is zero (no wet cell) refuses first, naming it; any other
mass is reported in the journal and on the record for the user to read, since a small
domain is a legitimate run. The Boussinesq executable prints no initial mass (its `Total zeta`
is 0 for a flat sea and for no water alike), so after its solve a run that states an fgout
grid is read at its first frame: written at `CLAW_T0` and holding no cell deeper than
`GEO_DRY_TOLERANCE` it refuses `GEOCLAW_NO_WATER` with the same sentence; a run with no fgout
or a first frame after its start has no such account and passes.

The bed is the engine's own list of topofiles, coarse to fine. The default deep surface
is an ETOPO relief data link over the declared grid extent. GeoClaw extends that
request by one level-1 cell and checks that the topofile set covers the same margin.
The matched fine bed extends past its domain by Clawpack's `num_ghost`
cells along each axis at the level forced by the matching flagregion
(level 1 without one). The run can state `CLAW_NUM_GHOST`. Meshers without
a bed halo use the domain bounds directly.
The `Topography`
composite on the wrapper takes the surfaces in that order, each a bed (a raster or
a case layer on the run's `vertical_frame`; use `to_datum` where its zero differs), and states one
`TOPO_TOPOFILES` row per surface. Authoring (`engines/geoclaw/authoring/topo.py`)
writes each as topotype 3, centre-registered, in EPSG:4326 with Clawpack's own
`Topography.write`. The surfaces the data links fetch (`deep_bed`, `bed`) are read in
EPSG:4326: the workflow's `read_frames()` states it and the fill asks every source that
takes a `target_crs` in it, because a read in a projected frame written back in lon/lat
loses its edges to the two resamplings. The tile mosaic's grid then covers the asked box
and its read window covers the grid plus one source cell. A surface handed in projected is
reprojected and trimmed of the corner wedges the reprojection leaves unmeasured, and a
node nothing measured refuses.
Nothing is merged or filled: GeoClaw takes the finest file at each point, and the
coverage rule above is applied to the UNION of the files. `TOPO_TOPOFILES` stated
beside the composite refuses by name.

The rupture is the `Fault` composite: `Fault({subfaults, x, y, times})` states every
value of each subfault under Clawpack's own `SubFault` names (location, depth, strike,
dip, rake, slip, length, width, `coordinate_specification`) and the lon/lat grid the
Okada displacement is summed on. A value left out refuses by name; nothing is scaled
from a magnitude or defaulted, and the magnitude is Clawpack's output, logged with the
rigidity it used. Authoring (`engines/geoclaw/authoring/dtopo.py`) writes one
topotype-3 dtopo with `DTopography.write` and states one `DTOPO_DTOPOFILES` row. Every
subfault's surface projection must lie in the level-1 box, and where the run states
topofiles at least one grid node under the projection must stand on water (finest
file at the node, below `GEO_SEA_LEVEL`); a rupture over land or outside the box refuses
before the solve, naming the subfault. `DTOPO_DTOPOFILES` stated beside the composite
refuses by name.

What a solved GeoClaw run publishes is its fixed grids, never the AMR frames: the
fgmax grid (`FGMAX_FGMAX_GRIDS`, a uniform grid whose geometry the record's `points`
states under `FGmaxGrid`'s own names `x1, y1, x2, y2, nx, ny`), the fgout grid
(`FGOUT_FGOUT_GRIDS`) and the gauges (`GAUGE_GAUGES`). `GEO.MODULE_OUTPUT` rows the maximum
depth, speed and surface elevation and the arrival time (`max_over_time`), the depth,
surface elevation and overland depth per frame (`field`), and a gauge's surface elevation
and depth (`series`); the reads (`modules/outputs.py`) go through Clawpack's own
`FGmaxGrid.read_output`, `FGoutGrid.read_frame` and `GaugeSolution`, and return each raster
as a `Rasters` read (north-up, cell edges from the grid's nodes, nodata NaN); `deliver`
writes the COGs under the run prefix and a `Raster` carries them: an fgmax product is one
untimed layer, the fgout frames one layer per frame, each stamped with its window
(`valid_from` to the next frame's instant, the last to the run's `CLAW_TFINAL`, or one cadence past itself where that leaves it no window; an instant
is the run's reference time plus the frame's seconds; a run states its own `event_time`, else its
reference time is the solve's start, said on the record as defaulted, and only a record carrying
neither refuses `RASTER_UNANCHORED`), which the plugin's Temporal Controller plays as it does a fetcher's
frames. A read of an output whose keyword the run did not state, a speed with
`FGMAX_NUM_FGMAX_VAL` below 2, a grid that is not lon/lat (`GEO_COORDINATE_SYSTEM` not 2)
or a file the run did not write refuses by name. Depth is TOTAL depth, drawn where the
engine calls the cell wet (`GEO_DRY_TOLERANCE`, read off the run); the maximum surface is
Clawpack's own `h + B` at the fgmax point; the arrival time keeps Clawpack's nodata where
no wave was flagged. The overland rows (`OVERLAND_DEPTH`, `MAX_OVERLAND_DEPTH`) also drop
the cells wet in fgout frame 0, which must be written at t = 0 - never the cells below
zero elevation; the fgmax one needs the fgout nodes on the fgmax nodes and refuses
otherwise. A series is read at the run's one gauge, a gauge number, or a Point standing on
a gauge (a Point off every gauge refuses with the nearest). A run stating more than one
grid of a kind has no one grid to read and refuses. `INUNDATION_LINE` (`outline`) is the edge of the maximum overland depth above the dry tolerance as a line, drawn nowhere along the grid's own border (the grid cut the water there); `MAX_RUNUP` (`peak`) is a point at the fgmax node of the wet cell whose bed stands above the initial sea (`GEO_SEA_LEVEL`) and whose maximum surface is highest, carrying that surface, the bed and the surface above the initial sea. Beside the products the workflow surfaces what the run was solved on, before the solve: the level-1 box and one polygon per flagregion (role input; levels and time window as properties), and for a Fault-family rupture one polygon per subfault (slip, depth, strike, dip, rake, rupture time) and the last dtopo instant's vertical displacement as a raster on a diverging ramp centred on 0 (role context); these are stored under the staged run's tag. Beside them is drawn only the point the source itself states, labelled by its kind, at its subfault's centroid as Clawpack places it: a `MomentTensorFault`'s "centroid"; a rupture whose subfaults state rupture times (a kinematic `Fault`, or a `FiniteFault`, whose inversion states them whether or not the run plays them) its "epicentre", the one subfault breaking at 0 s - none when every subfault breaks together, when none or several break at 0, and for every other source. A run stating `catalogue_epicentre` 'fetch' also draws the real event's USGS catalogue epicentre (its preferred origin, `usgs.comcat.origin`) for the ComCat event its `FiniteFault` or `MomentTensorFault` names, refusing when it names none (`GEOCLAW_EPICENTRE_NO_EVENT`); unstated or 'none' draws none. A template's own `OUTPUTS` and `CAPTIONS` publish beside
the module table through the same `publish_outputs` shape as MODFLOW's: a placed read is a
`series` at a gauge, a `field` over the fgout grid or a `max_over_time` over the fgmax grid.

A primitive's `at`, `along` and `within` name run inputs; the runtime's one `anchors_of` reads them off the run for every engine's launch, and each rejoins its primitive at publish.

### The GeoClaw template: `geoclaw_tsunami_inundation`

The first GeoClaw template (`templates/geoclaw/geoclaw_tsunami_inundation.yaml`) takes R. J. LeVeque's Copalis Beach tutorial
(`CopalisBeach/example2/setrun.py`) as its values over the GeoClaw interface (`engines/geoclaw/bare.py`), which declares the inputs, the named grid recipes and the names the run writes itself. The caller states the places: `extent` (the level-1 box), `source` and
`approach` (the rupture's sea and the sea to the coast), `domain` (the coast) and `seed` (a point on the water), plus
`event_time`, the label of the rupture's t = 0 - a scenario has no date, the solve's start is never one, and a run that
writes fgout frames without it refuses before the solve. The grid recipe (`TSUNAMI_MESH`) is the tutorial's seven levels (ratios
`[2,5,2,2,2,3]`) with its three regions over the stated boxes and one more holding the `domain` at the finest level from t = 0,
so fgout frame 0 is the initial sea at the resolution the overland products are read at. The `FixedGrids` composite puts the
fgmax and fgout grids on the finest cells that cover the `domain`, on the same nodes.

The bed is the fetched finest surface at the `domain` (the BED row) over a deep rung over the whole grid (ETOPO 2022, or
`deep_bed`), two topofiles, nothing merged; a deep rung on a different zero requires an explicit `to_datum` move. `GEO_SEA_LEVEL` is the offset of the template's tidal datum (`sea_level_datum`, MHW, as in the tutorial) on that
frame, measured by the same row at the seed and never moved, unless the run states it. The rupture is the `SiftFault`
composite: NOAA PMEL SIFT unit sources (`noaa.pmel.sift_unit_sources`) slipped by the tutorial's ASCE_SIFT_Region2 slips, each a
Fault subfault, the dtopo grid being the one Clawpack's `create_dtopo_xy` lays (10 arcsec, 1 degree margin); no slip anywhere is
no rupture. `FiniteFault` is the rupture of a real earthquake: the record `usgs.comcat.finite_fault` reads from the event's USGS
finite-fault product (ComCat names the `complete_inversion.fsp`; the parse takes segment strike and dip, Dx and Dz and the
row count from the file's own headers) becomes one Fault subfault per row, centred (`centroid`), at the inversion's slip with
no rigidity or scaling. It refuses beside any other rupture (`Fault`, `SiftFault`, the keyword). A rupture is static (one
final dtopo, Clawpack's two-instant limit) unless the statement says `rupture_type: 'kinematic'` (Clawpack's own word, on
`Fault` and `FiniteFault`): each subfault then carries `rupture_time` and `rise_time` (a `FiniteFault` takes the record's
TRUP and RISE), the statement states `rise_shape` ('linear' or 'quadratic', the two Clawpack's `rise_fraction` offers; the
FSP's asymmetric cosine is neither, so none is defaulted and an unstated or unknown one refuses), and Clawpack writes the
dtopo at the instants `times` lists, each subfault's share of its slip at that instant. A `FiniteFault` may state `times` as
one interval in seconds, the instants then running from 0 to the first multiple at or past the largest TRUP + RISE; a `Fault`
whose last instant precedes the rupture's end refuses (`GEOCLAW_FAULT_KINEMATIC_UNFINISHED`), since the engine holds the last
frame. A `FiniteFault` stating `event_id` (and a `finite_fault` name) has the workflow fetch the record as a declared row, the
way it fetches SIFT unit sources; a record the run already holds under that name wins and nothing is fetched. `SlabFault` is a rupture the user states on the real subduction interface: the record `usgs.slab2` reads from USGS Slab2 (one tarball downloaded once through the cache; depth, strike and dip per zone, positive-down depth) and a rectangle - an anchor point (top-edge midpoint or centre), `length` along strike, `width` down dip, the subfault size, `rake` and `slip` - none defaulted, the lengths required to divide into whole subfaults. Subfaults are walked along the interface in half-subfault steps and each centre reads depth, strike and dip from the slab at that centre, so a planar subfault is an approximation of a curved surface; a place Slab2 masks or two zones hold refuses (the nearest node named, the zone to state). It is static, and refuses beside any other rupture. `MomentTensorFault` is a magnitude-only source: the record `usgs.comcat.moment_tensor` reads (every ComCat moment-tensor product of the event, none preferred; the centroid is the product's derived origin) and four picks the user states - the solution by code, the nodal plane (1 or 2), the published scaling relation by name and the placement (the published centroid, or the depth `usgs.slab2` reads at that centroid). The relation is a pure helper (`engines/geoclaw/helpers/scaling.py`), one paper table each, cited by table and page; Wells and Coppersmith 1994 Table 2A (subsurface length and downdip width, by slip type) and Thingbaijam, Mai and Goda 2017 (subduction-interface length and width, coefficients read from OpenQuake's `thingbaijam2017.py`, range the paper's database Mw 5.4 to 9.2) are built; Strasser 2010 and Blaser 2010 have no open copy. Length and width come from Mw at the scalar moment; a magnitude outside the regression's fitted range refuses. The one subfault carries the plane's strike, dip and rake and slip M0 / (mu L W) with Clawpack's SubFault rigidity. It is static and refuses beside any other rupture. `InitialSurface` opens the sea at a stated raster instead (a qinit file of type 4). The workflow stages only the
case section the worker reads (`stage_run(case=)`), publishes the module table through `publish_reads`, and its record is the
outline of the fixed grids. The verification twin (`geoclaw_tsunami_zero_fetch`) runs Thacker's oscillating paraboloid, stated
and synthetic, against its analytic solution; `geoclaw_tsunami_continued` runs it in two legs, the second restarted from the first's checkpoint.

### The GeoClaw storm-surge template: `geoclaw_storm_surge`

The second GeoClaw template (`templates/geoclaw/geoclaw_storm_surge.yaml`) takes Clawpack's `storm-surge/ike` setrun for its
values (the grid is `STORM_SURGE_MESH`) and a real storm for its forcing. `Storm` is a composite beside the faults: it reads the points `noaa.ncei.ibtracs`
returns for ONE storm (several refuse naming them) and writes the fixes spanning CLAW_T0 to CLAW_TFINAL as GeoClaw's storm
file through Clawpack's `Storm` writer, in SI units (`engines/geoclaw/authoring/storm.py`), setting `SURGE_STORM_FILE`. The
wind model, drag law and refinement are the body's own keywords (`SURGE_STORM_SPECIFICATION_TYPE` takes any model the engine
reads a track for, by its integer or Clawpack's own lower-case name; the DeMaria model is stated as 7, since the writer lower-cases a name and its table keys that one 'DeMaria'); Clawpack's writer omits a kept fix without the radius of maximum wind and gives one without the outer radius its 500 km
default, a warning saying how many fixes were omitted and which took the default; a track that begins after the run or ends
before it, or that has fewer than two fixes with a radius of maximum wind spanning the run, refuses. The
workflow fetches the track (`storm_name` and `season` over the level-1 box) and, with no stated `event_time`, counts the run
from the storm's last landfall fix (`USA_RECORD` L). The run opens three days before landfall, so FixedGrids and the overland
mask start at CLAW_T0, and the seed gauge listens over the whole run. Friction is the example's domain-wide Manning law as
`GEO_MANNING_*`, or a run's own `FRICTION_VARIABLE_FRICTION` with `FRICTION_FRICTION_REGIONS` (the example's two regions write the
same `friction.data` as its setrun); the engine then reads the coefficient from aux slot `FRICTION_FRICTION_INDEX` (counted from zero,
written one higher) and ignores the depth law, so a run states `CLAW_NUM_AUX` of at least that slot plus one and a matching
`AMR_AUX_TYPE`, and a Manning law the run states beside variable friction, regions without the switch, or too few aux slots refuse;
a template's Manning law yields. Friction files stay unsupported. the sea stands at the MHW offset NOAA VDatum measures at the seed. Outputs are the fixed grids and gauges.

### The GeoClaw Boussinesq module: `geoclaw_bouss`

GeoClaw has two modules. `geoclaw` is the shallow-water body; `geoclaw_bouss` is the same rundata plus Clawpack's `BoussData` group
(`bouss.data`: `BOUSS_BOUSS_EQUATIONS` 0 SWE, 1 Madsen-Sorensen, 2 SGN; `_MIN_LEVEL`, `_MAX_LEVEL`, `_MIN_DEPTH`, `_SOLVER` 1 GMRES,
2 Pardiso, 3 PETSc; `_TSTART`), its dictionary extracted by the same extractor, its composites, outputs and reads the shallow-water
body's. The worker image carries a second executable beside `xgeoclaw`: `xgeoclaw_bouss`, compiled once at build from
`examples/bouss/radial_flat`'s own Makefile against PETSc (built from its release tarball, 3.23 or later is what Clawpack 5.14
needs) and MPICH, with GeoClaw's standard `qinit.f90` where radial_flat carries its own Gaussian hump. A run states
`module: geoclaw_bouss` on any GeoClaw template's values (the template's STEERING body is rebased onto the module's wrapper, same
assertions) `cores`, the MPI process count (unstated 1, at most this box's cores; shallow-water runs take none) and `threads`, the OpenMP thread count of each process (exported as `OMP_NUM_THREADS`; unstated 1, so the run holds the cores it declares as a TELEMAC run does; `cores` times `threads` past this box's cores refuses; only `xgeoclaw_bouss` is compiled with OpenMP, so shallow-water runs take none); the staged
case names the module and the worker runs `xgeoclaw`, or `mpiexec -n <cores> xgeoclaw_bouss` with Clawpack's own
`petscMPIoptions`. A module the worker has no executable for refuses by name (`GEOCLAW_CASE_MODULE_UNKNOWN`), as does a BOUSS_
keyword on a shallow-water run. `CLAW_NUM_EQN` is the module's, never a template's or a run's: 3 on `geoclaw`, 5 on
`geoclaw_bouss` (the equation count each executable is compiled for), and a stated value the module cannot run refuses
(`GEOCLAW_NUM_EQN_FIXED`). The aux layout stays the template's.

## Standing constraints - data, mesh, solve and module surface

Data
- A source row is the only statement of what it covers (class, place, time span, cell, vertical zero, unit per value column); no caveat prose repeats it.
- A bed row states its vertical datum from the dataset's documentation, never inferred from bytes; a row that cannot state one is refused as a bed. A mosaic mixing datums is not a bed source. The run counts every elevation from the bed's one zero.
- Thalweg and stream burning are never a bed source.
- A catalog library fetches STAC rows; datum, resolution and style stay on the source row.
- A bed lays an ordered list of surfaces first-wins, states over water and land what each painted and what nothing measured, and paints nothing silently; a wider surface paints only outside the cut polygon.
- An object a run consumed is pinned by its journal record while a case holds one of the run's layers; a deleted case releases it.
- A domain is one closed polygon however filled; its own boundary, minus inflow/outflow/open/rating_curve runs, is the shoreline. A box is not a domain; a question that cuts its domain from a box declares the box as its own slot.
- A boundary run is two Points on the domain edge and a type (wall by default); stating none is an answer.
- A series opens at the instant asked about, inside the record, with earlier readings at negative times; a record not spanning the window refuses naming the nearest sample.
- A data source is reached through `search` and `pick` (case.py's `find(...).fetch(...)`); no fetcher is a tool the model is told of.
- A rung whose load-bearing assumption fails live is not shipped.

Mesh
- A bed is topobathy from one source; an unmeasured node refuses by name with the coverage feedback, never a mean, zero or plane.
- A boundary role is a contiguous run; a node two faces claim refuses. A boundary walk that visits a node twice refuses by name.
- Topology is written for every accepted mesh; a closed basin states its whole boundary is wall.
- A result or geometry pair that cannot be read or written refuses naming the file; a half-written pair is a refusal, never a return value.
- An op's kwargs bind to the real callable's signature; an unknown op refuses with the nearest names.
- The mesh front knows no engine; no mesh module imports an engine's workflows. Scripts run inside a solver box import nothing of the server.

Solve
- The run report is written whatever the child does; success is a clean exit and every declared result file on disk; a case declaring no results refuses.
- Server-known facts are copied verbatim by the worker; a worker-measured fact that cannot be measured is an absent key, never a zero.
- A strict gate refuses unknown fields and names the parser stamp.
- A solve is sized in cores through the module's own parallel-processors keyword; a count past the box's cores refuses.
- A continuation fills the module's previous-computation slot with the earlier result's layer; a result whose node count differs refuses with both counts.
- The executor imports no engine; workers import no product package; readers import no worker code; a result format has one parser, the engine's.
- One typed check stands between the authored run directory and the image: every steering-named file present, boundary file matching the geometry walk, every liquid face carrying a value, series covering the window, bed whole.
- A reach outflow stage is the normal depth for the discharge the same run prescribes. A catchment outlet holds a derived stage-discharge curve.
- A cut is a polygon stated on the domain line; the reflecting faces and the transect are read from the domain's recorded cuts, so no second statement of the structure exists.
- A dredge cuts only what the stock under the fairway holds.
- A boundary states itself twice, as the code quad per node and as a prescribed value at its number; the two always agree.

Module surface
- Keyword names are the dictionary's own, verbatim; every slot carries the dictionary's help as plain words; the engine default is surfaced and never written to the deck.
- A keyword with no dictionary default and nothing set is open, lists included; unstated, it is the template's to state.
- A value the engine takes as constant or as a file of instants is stated as whichever the record measured.
- A keyword's plausibility bounds live in a sidecar beside the dictionary row; the dictionary is the image's and is never written into.
- A composite sets only presence (the arming keyword, the file it writes), never a choice the dictionary offers; a capability expressed as keywords on a host deck is a composite on the host wrapper.
- A body extends its wrapper and nothing else; a body reads no value a fill produced; a structural fork is a template, never a param switch.
- A filled slot names the layer that answered it (template, fill, composite, run); an engine default is the slot's absence.
- The review is the workflow's view of the sheet; nothing executes until the user runs or AUTO is on.
- The serializer is the one writer of the steering format; no other module spells and assigns a keyword in a string.
- The settle and each input fill their own keywords by the engine's names; a template-stated keyword wins over the settle's, the floor over both.
- The run holds one mapping keyed by plain name.
- The committed dictionary is compared to the image's; a missing image skips and says so.

A template source link may state a positive rank in `fetch.source`. Before planning, its case script states that
rank explicitly; planning expands it to a named source and preserves the chosen rank in a comment.
