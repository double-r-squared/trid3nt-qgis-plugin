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
