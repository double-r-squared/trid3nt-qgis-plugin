# EPANET - the water distribution engine

An EPANET run is one `.inp` the worker's image solves with EPANET 2.2.0 (`runepanet` and `libepanet2.so`, MIT,
the USEPA/EPANET2.2 Linux release). The engine package is `workflows/epanet/`; it sits on the runtime's skeleton
the MODFLOW package sits on, and the runtime's fill, review, journal and the one stager are shared unchanged. What is
the engine's own is the network file the authoring reads and overrides, the keyword wrapper, the staged check and
the worker.

## The network is the model

The data is not fetchable in general: pumps, valves, tanks, reservoirs, controls, roughness and reaction data
are a utility's own. The bare entry therefore takes a supplied network, `inp`, an `.inp` file or the URI of a staged
one, copied into the case and pinned. A run with no `inp` refuses `EPANET_NETWORK_UNSTATED`. The bare template is
`epanet`: `c.model("epanet", inp="Net1.inp", DURATION="48:00")`.

## One wrapper over the keyword sections

`scripts/extract_epanet_dictionary.py` reads EPANET 2.2.0's own User Manual, Appendix C.2 (`input_keywords.rst`,
tag 2.2.0), into `modules/module_input/epanet.json`: 42 `keywords` for `[OPTIONS]`, `[TIMES]`, `[REPORT]` and
`[ENERGY]`, spelled `<SECTION>_<KEYWORD>` (`TIMES_DURATION`, `OPTIONS_DEMAND_MODEL`), and the entity tables as
`sections`, kept as the manual states them. The rows are never hand edited. The extractor refuses a value cell
it cannot read, reads a default only where the prose spells one literal, and records the table rows it does
not expose (a `[REPORT]` parameter line, a per-pump `[ENERGY]` line). The dictionary and the worker are one release,
2.2.0; a test pins both.

A stated keyword overrides the file: `authoring/native.py::override` replaces the lines the keyword names, or adds
the line (and the section) the file lacks, and leaves every other line as it was. A run with no stated keyword
solves the supplied bytes. With an override the original is staged as `supplied.inp` and the authored file as
`run.inp`. The values the file itself states appear in the review with origin `file`.

## The staged check

`authoring/staged_check.py` reads the staged `run.inp` the way the engine does and refuses by code before dispatch:
`EPANET_NO_FIXED_GRADE_NODE` (no reservoir and no tank), `EPANET_LINK_ENDPOINT_MISSING`, `EPANET_DUPLICATE_ID`,
`EPANET_REFERENCE_UNRESOLVED` (a pattern, a curve or a control's link or node the file never states),
`EPANET_LEAKAGE_UNSUPPORTED` (the 2.3 release's `[LEAKAGE]` on the 2.2.0 engine),
`EPANET_HYDRAULICS_FILE_UNSTAGED`, `EPANET_UNITS_UNRECOGNIZED` and `EPANET_INPUT_UNREAD` (WNTR cannot parse it).
The file states no coordinate system. A run that places the network on a map (`georeferenced`, which a template
that publishes node and link layers states) refuses `EPANET_NETWORK_CRS_UNSTATED` unless the run states an EPSG
code or the file's `[BACKDROP] UNITS` is `DEGREES`; a stated code needs a `[COORDINATES]` row per node and
refuses a code that contradicts the degrees. The bare entry places no map, so it asks for none.

## The worker

`workers/epanet/` is `python:3.11-slim` plus the pinned release (sha256 checked at build) and a stdlib
entrypoint; WNTR authors and reads in the daemon, never in the image. The container runs `--network none`
over the bind-mounted run directory: `runepanet run.inp epanet.rpt epanet.out`. The run is complete only with
the exit code zero AND the report's `Analysis ended` sentence AND a non-empty `epanet.out`; the worker states
each in `epanet_metrics.json` (engine version, warning count, output bytes) and the engine's exit verdict
reads it. The warnings the engine prints do not fail a run; their count is recorded.

## What is not here yet

Reading the binary output to the map (node and link layers, charts), the water-quality and pressure templates,
the fetched-mains network and the calibration piece are later legs. The bare run's result is the report and the
binary output under the run prefix.
