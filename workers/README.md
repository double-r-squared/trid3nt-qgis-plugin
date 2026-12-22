# `workers/` - solver worker code

Worker code for the engines the agent dispatches through the shared
`run_solver` / `wait_for_completion` seam
(`trid3nt/solver/solver.py`). This is a LOCAL-FIRST repo:
workers run on this machine, dispatched by the agent's local solver backend -
there is no live Cloud Run / AWS Batch deploy here. A worker is the engine room:
a staged run directory in, results out, no network and no opinions of its own.

## Files

| file | what it is |
| --- | --- |
| `conftest.py` | Puts this directory on the path so the worker's own tests import it as a package. |

## Subfolders

| subfolder | what lives there |
| --- | --- |
| `telemac/` | The shared TELEMAC and MASCARET solver worker. The daemon runs TELEMAC steering scripts over `third_party/opentelemac` and reads SELAFIN in process. `entrypoint.py` solves the module declared in the staged manifest and writes results and module metrics into the mounted directory. MASCARET uses the opentelemac launcher and records the native completion marker in `mascaret_metrics.json`. The supervisor uploads the mounted outputs and writes `completion.json`. |
| `modflow/` | The MODFLOW solver worker: mf6 6.7.0 (public domain, the same pin `scripts/fetch_binaries.sh` installs) beside a stdlib-only `entrypoint.py`. It reads `manifest.json`, runs `mf6` - optionally `--mode validate` first, which DAMOCLES's staged check will drive - and writes `modflow_metrics.json` with mf6's own normal-termination verdict. FloPy authors in the DAEMON and never enters this image. |
| `geoclaw/` | The GeoClaw solver worker: two prebuilt executables compiled ONCE at image build (clawpack v5.14.0): `xgeoclaw` from chile2010's `.exe` target and `xgeoclaw_bouss`, the Boussinesq one, from radial_flat's Makefile against PETSc 3.23.7 and MPICH (run under `mpiexec -n <cores>`), beside a stdlib-only `entrypoint.py`. It runs the staged `.data` directory with no compile and no authoring and writes `geoclaw_metrics.json`, whose verdict reads GeoClaw's own sentences - mass line, Done-integrating time vs the staged `tfinal`, frame count - because a plain-Fortran `stop` exits 0. No netcdf in the image: ascii topotypes only, type 4 refused by name. |
| `pestpp/` | The PEST++ worker: the PEST++ 5.2.27 linux release, the same mf6 6.7.0 release the MODFLOW worker holds and pyEMU 1.7.0 (which a PstFrom interface's forward-run script imports in every trial), all pinned, beside a stdlib `entrypoint.py` and `pestpp/modflow_trial.py` (a MODFLOW study's trial: each pilot-point array laid with numpy, then mf6). It copies the staged study directory once per agent into the container's `/work`, runs one manager in `/data` and its agents on the loopback, and writes `pestpp_metrics.json` with PEST++'s own `analysis complete` verdict. `Dockerfile.telemac` builds the same entrypoint and PEST++ release on the TELEMAC worker image, with `pestpp/telemac_trial.py` (a trial's outflow level at its own friction or moved by its offset parameter, and the gauges' datums) and the steering driver, for studies whose trials run TELEMAC. |
| `epanet/` | The EPANET worker: the USEPA EPANET 2.2.0 Linux release (`runepanet` + `libepanet2.so`, MIT, pinned by SHA-256) beside a stdlib `entrypoint.py`. It reads `manifest.json`, runs `runepanet` once over the staged `.inp` and writes the report, the binary output and `epanet_metrics.json` back into the run directory. WNTR authors and reads in the DAEMON and never enters this image. |
| `openquake/` | The OpenQuake worker: GEM's official `openquake/engine` image at the LTS release 3.23.5, pinned by digest and unmodified, beside a stdlib `entrypoint.py`. It reads `manifest.json`, runs `oq run job.ini --exports csv` once and writes the CSV exports and `openquake_metrics.json` into the run directory. The layer runs as the container's root so a rootless docker daemon can write the bind-mounted run directory. |
| `pelicun/` | The Pelicun worker. The pinned Python environment holds Pelicun and SimCenter DLML. Staged assets and demands produce flood loss ratios or earthquake damage probabilities and expected repair costs, a log and completion metrics. |
| `swmm/` | The SWMM worker: EPA SWMM 5.2.4 (public domain) compiled from the pinned source archive in a build stage, so the image carries only `runswmm` + `libswmm5.so` beside a stdlib `entrypoint.py`. It reads `manifest.json`, runs `runswmm` once over the staged `.inp` and writes the report, the binary output and `swmm_metrics.json` (the engine's closing verdict, error and warning counts, the continuity errors as printed) back into the run directory. PySWMM authors and reads in the DAEMON and never enters this image. |

    docker build -t trid3nt-local/telemac:latest workers/telemac/   # or scripts/build_telemac_image.sh
    docker build -t trid3nt-local/modflow:latest workers/modflow/
    docker build -t trid3nt-local/geoclaw:latest workers/geoclaw/
    docker build -t trid3nt-local/pestpp:latest workers/pestpp/
    docker build -t trid3nt-local/epanet:latest workers/epanet/
    docker build -t trid3nt-local/openquake:latest -f "$PWD/workers/openquake/Dockerfile" "$PWD/workers/openquake"
    docker build -t trid3nt-local/swmm:latest workers/swmm/
    docker build -t trid3nt-local/pelicun:latest -f "$PWD/workers/pelicun/Dockerfile" "$PWD/workers/pelicun"
    docker build -t trid3nt-local/pestpp-telemac:latest -f workers/pestpp/Dockerfile.telemac \
      --build-context engine=trid3nt/engines/telemac/authoring/engine_scripts workers/pestpp/

Each entrypoint handles SIGTERM from `docker stop`, asks its engine to stop, waits for it, and records `stopped`
in its metrics. GeoClaw uses a `STOP` file and PEST++ uses `pest.stp`. TELEMAC's stepped worker uses `trid3nt.stop`.
The TELEMAC-2D launcher gets SIGUSR1 on its ready solver ranks. The image relinks its SPECIAL library with the
installed compiler and objects so both 2D loops agree across MPI ranks before writing the final frame and
leaving the loop. Other TELEMAC launchers and MASCARET receive SIGTERM.

Env gates and measured runtimes: `docs/site/engines.md`.
