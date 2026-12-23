# MASCARET engine

MASCARET solves 1D hydraulics in the shared `trid3nt-local/telemac:latest` image. The image installs conda-forge
opentelemac `v9.0.0` under `/opt/conda/opentelemac`. The solver loads `mascaret` by name. This engine accepts a staged deck.

## Dictionary

`scripts/extract_telemac_dictionary.py` regenerates the 365 keyword rows in
`trid3nt/engines/mascaret/modules/module_input/mascaret.json` with the upstream `TelemacDico` reader. The file
examined is `sources/mascaret/mascaret.dico` at tag `v9.0.0`, with SHA-256
`dd4ed1a3b3dc20872378ddc6363e949b05637c63d1ef4be718c9188a6aa96af5`. Rows keep the engine's English keyword, type,
arity, help and XML `PATHNODE`, including empty paths. They carry defaults and choices where the corresponding English
field exists. `SUBMIT` preserves the engine's tokens because their order varies between rows. [Upstream dictionary](https://gitlab.pam-retd.fr/otm/telemac-mascaret/-/blob/v9.0.0/sources/mascaret/mascaret.dico)

## Worker contract

The local solver binds the run directory at `/data` and declares `--network none`. A manifest's
`case.module` is `mascaret`. `case.steering` names a staged `.xcas` basename and `case.results` lists the basenames
the deck will write. These outputs must start absent. The worker calls the image's
`/opt/conda/opentelemac/scripts/python3/mascaret.py`, which launches the installed MASCARET executable at
`/opt/conda/opentelemac/builds/gnu.shared/bin/mascaret`. The deck supplies the geometry, initial conditions and boundary
laws it needs. [Upstream launcher](https://gitlab.pam-retd.fr/otm/telemac-mascaret/-/blob/v9.0.0/scripts/python3/mascaret.py)

The supervisor uses the manifest's top-level `outputs` patterns for upload. Those patterns include the result and
`mascaret_metrics.json` when the caller needs them in object storage.

`mascaret_metrics.json` reports `status`, `correct_end` and the native verdict from the solve listing. Success requires a
clean launcher exit, the native `FIN CORRECTE DU CALCUL` marker and nonempty files for every declared result. The marker
comes from the Fortran termination phase. The typed failure `MASCARET_INPUT_UNREADABLE` carries the file name when the
native reader reports a named input basename it could not open. The engine reads the metrics file for the local
supervisor's exit verdict. [Upstream main program](https://gitlab.pam-retd.fr/otm/telemac-mascaret/-/blob/v9.0.0/sources/mascaret/homere_mascaret.f90)

## Per-step API

The image also carries `telapy.api.masc.Mascaret`. It exposes interval calls `compute(t_0, t_end, time_step)` and
`compute_bc(...)`. The upstream `StudyMascaret.run_model_boucle` advances by calling `compute` repeatedly over
one-step intervals. This is the per-step entry for a future API driver. This worker drives the native launcher and
waits for the run's completion verdict. [Upstream API](https://gitlab.pam-retd.fr/otm/telemac-mascaret/-/blob/v9.0.0/scripts/python3/telapy/api/masc.py) [Upstream stepped driver](https://gitlab.pam-retd.fr/otm/telemac-mascaret/-/blob/v9.0.0/scripts/python3/telapy/tools/study_masc.py)

## The deck

`modules/__init__.py` loads the dictionary as a `Module`; a row that carries no `identifier` is spelled from its keyword's
words (`TIME STEP` is `TIME_STEP`), so a keyword is stated by either. `authoring.xcas` writes the `.xcas` of one reach
element by element in the order the engine's own examples use. An element's value is the keyword stated by name, else what
the supplied files fix, else the dictionary default; a keyword with none of the three refuses, all of them named at once. A
file-fixed element refuses a stated keyword. The files fix: the geometry's name and its first and last abscissa, the profile
numbers, the laws and their numbers, the initial water line and its format, the result (`run.opt`, OPTHYCA, an ASCII table),
the listing, the restart name, the run's end (`MAXIMAL TIME`, the upstream law's last time, unless stated) and the planimetry
step (the geometry's height over `NOMBRE DE PAS DE PLANIMETRAGE`).

The mesh is method 5, the engine's series with its profiles, because method 2 reads zone rows the deck does not carry. The
spacing between computation sections, `PAS D'ESPACE DE LA SERIE`, is the user's; the friction coefficients `MAIN CHANNEL
COEFFICIENT` and `FLOODPLAIN COEFFICIENT` have no engine default and no source in the catalog, so a run states them.

## The initial water line

An unsteady kernel refuses to start without a water line (engine error 349). The engine's steady kernel writes it: the
published examples 19 and 22 ship the `sarap.xcas` that does. The template takes the line as a file, a LIDO `.lig` or an
OPTHYCA `.opt`, over the whole reach, and does not make it.

## Flood wave

The bare model `mascaret` solves a native `.xcas` with the files it names, as written. The template
`mascaret_flood_wave` routes an upstream discharge law down one reach. It takes `geometry` (a `.geo` of one reach, profiles
in increasing abscissa), `initial_line`, `hydrograph` (seconds and m3/s under the engine's `.loi` header), the downstream
end as `rating_curve` (elevation and discharge) or `normal_depth` true (the engine's normal-depth condition on the last
profile), and `reach`, the centreline in longitude and latitude from the first profile downstream. The `.geo` has no
position: the profiles' abscissas are metres along that line, which must be at least as long as they span. The kernel is
the engine's default, the transcritical one, stepped at the engine's Courant number from an initial `TIME_STEP`; a step
fixed by hand breaks it. `PERIOD_FOR_STORAGE` is steps, so a stored instant is a step count into a Courant-controlled run.

The run publishes a point layer of every computation section (bed elevation, peak water level, peak depth, peak discharge
and when it peaked) and three charts: bed and peak water level along the reach, peak discharge along it, and discharge
hydrographs at five evenly spaced sections. A section the wave has not reached by the run's end shows the initial flow's
own peak. The chart builder clips inline data at its own row limit.

The published example 14 is the canary's input (`mascaret_flood_wave_zero_fetch`), placed on a stated line: it is a
validation channel, not a river. A fetched twin needs a reach's sections and an observed hydrograph over the same river;
the catalog holds a bed and reaches but no routine that cuts sections from them.
