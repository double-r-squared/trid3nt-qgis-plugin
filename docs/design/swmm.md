# SWMM - the stormwater engine, engine side

A SWMM run is one `.inp` the worker's image solves with EPA SWMM 5.2.4 (`runswmm` and `libswmm5.so`, the
USEPA/Stormwater-Management-Model release, public domain). The engine package is `workflows/swmm/`: the engine file
the executor is specialized by, its typed errors and the committed dictionary. The module wrapper, the PySWMM
authoring, the outputs and the templates are the SDK side and are not built here.

## The pin

The release is the tag `v5.2.4`, its source archive pinned by SHA-256 in `workers/swmm/Dockerfile` (`SWMM_VERSION`,
`SWMM_SHA256`) and in `scripts/extract_swmm_dictionary.py` (`SWMM_REF`, `SWMM_ARCHIVE_SHA256`); a test holds the two
equal. The release ships a Windows zip only, so the image compiles the pinned archive with CMake in a build stage and
the final stage carries `runswmm`, `libswmm5.so` (found through RUNPATH `$ORIGIN`) and the OpenMP runtime, no compiler.

## The dictionary

`scripts/extract_swmm_dictionary.py` reads the release's own C source out of the pinned archive into
`modules/module_input/swmm.json`. The engine's source is the authority on what it reads, so the dictionary comes from
it and not from the manual's input-file appendix:

- `keywords` - one row per `[OPTIONS]` word of `OptionWords` (`keywords.c` over the strings of `text.h`), typed and
  given choices by how `project_readOption` reads it, and one row per `[REPORT]` word `report_readOptions` reads.
  Identifiers are `<SECTION>_<WORD>` (`OPTIONS_FLOW_UNITS`, `REPORT_CONTINUITY`).
- `sections` - the 57 section tokens of `SectWords`, each as the prefix the engine matches (`[OPTION` reads
  `[OPTIONS]`). The line format of an entity section is code in `input.c`, not a table, and is not in the dictionary.
- `vocabularies` - every keyword table of `keywords.c` as the words the engine accepts (`FlowUnitWords`, `XsectTypeWords`).
- `unexposed` - a keyword the engine reads and ignores.

A default is written only where `setDefaults` assigns the option a literal the option's own reader takes back
unchanged: a choice word, a number, a time step as `HH:MM:SS`, a percent as the input percent. A date, a sweep day, a
directory or a value the engine derives states no default. The comment on the `setDefaults` line rides in the help.
The extractor refuses an option whose reader it cannot place, by name, and a second run reproduces the committed JSON
byte for byte; the six solver files it reads are committed under `tests/fixtures/swmm/`, each checked by SHA-256.

## The worker

`workers/swmm/` is `python:3.11-slim` plus the compiled engine and a stdlib entrypoint; PySWMM authors and reads in the
daemon, never in the image. The container runs `--network none` over the bind-mounted run directory:
`runswmm run.inp swmm.rpt swmm.out`. `runswmm` exits 0 whatever happened, so the verdict is the engine's own words:
the console's closing sentence (`There are errors.` / `There are warnings.`), the report's `ERROR` lines, and a
non-empty `swmm.out`. A run is complete only with exit 0, a closing verdict of clean or warnings, no error line, and
every declared result file on disk. `swmm_metrics.json` states the engine version, the verdict, the error and warning
counts, each continuity error as the report prints it, and the output size; the engine's exit verdict
(`engine.classify_exit`) reads it.
