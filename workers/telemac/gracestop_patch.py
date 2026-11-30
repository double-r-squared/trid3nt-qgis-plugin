"""Build the TELEMAC-2D launcher signal handler from the installed objects.

The 2D executable and user-Fortran decks both link the SPECIAL library.
Other launchers and the stepped API link their own SPECIAL variants.
Refuse to rebuild when the installed source or its object list drifts.
"""

import configparser
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic


_FLAG = "      LOGICAL :: BREAKER = .FALSE.\n"
_SIGNAL = "      INTEGER, PARAMETER :: SIGUSR1=16\n"
_HANDLER = "        BREAKER = .TRUE.\n"
_TRAP = """      SUBROUTINE TRAPSIG
      IMPLICIT NONE
!      INTEGER ISIGNAL, SIGNAL
!
!SGI        ISIGNAL = SIGNAL(SIGUSR1, HANDLER, -1)
!LINUX      ISIGNAL = SIGNAL(SIGUSR1, HANDLER)
!IBM        CALL SIGNAL(SIGUSR1, HANDLER)
!
!  CHOICE HERE : NOTHING
!       ISIGNAL = SIGNAL(SIGUSR1, HANDLER, -1)
!
      END SUBROUTINE TRAPSIG
"""
_AGREEMENT = """      SUBROUTINE TRAPSIG
      USE BIEF_DEF, ONLY: NCSIZE
      USE INTERFACE_PARALLEL, ONLY: P_MAX
      IMPLICIT NONE
      LOGICAL, SAVE :: INSTALLED = .FALSE.
      INTEGER :: STOP_REQUEST
!
      IF (.NOT.INSTALLED) THEN
        CALL SIGNAL(SIGUSR1, HANDLER)
        INSTALLED = .TRUE.
      ENDIF
! Only the step check writes BREAKER, so a late signal cannot change
! which ranks leave this step after they agree on the stop.
      STOP_REQUEST = 0
      IF (STOP_PENDING) STOP_REQUEST = 1
      IF (NCSIZE.GT.1) STOP_REQUEST = P_MAX(STOP_REQUEST)
      BREAKER = STOP_REQUEST.EQ.1
      END SUBROUTINE TRAPSIG
"""
_FV_STOP = """      ARRET3=.FALSE.
      CALL TRAPSIG()
      IF(BREAKER) ARRET3=.TRUE.
"""
_FV_FINAL_FRAME = """      ARRET3=.FALSE.
      CALL TRAPSIG()
      IF(BREAKER) THEN
        ARRET3=.TRUE.
! The FV output clock does not consult the step-based printout period.
        LEO=.TRUE.
      ENDIF
"""
_LIB_RPATH = "-Wl,--disable-new-dtags,-rpath,$ORIGIN/../../../../lib:$ORIGIN/."
_EXE_RPATH = "-Wl,--disable-new-dtags,-rpath,$ORIGIN/../../../../lib:$ORIGIN/../lib"


def _patched_source(path: Path, replacements: dict[str, str]) -> str:
    source = path.read_text()
    for expected, replacement in replacements.items():
        source, count = re.subn("^" + re.escape(expected), replacement, source, flags=re.MULTILINE)
        if count != 1:
            raise SystemExit(f"GRACESTOP_PATCH_SOURCE_DRIFT: {path}")
    return source


def _objects(build: Path, section: configparser.SectionProxy, rebuilt: dict[str, Path]) -> list[str]:
    directory = build / "obj" / section["path"].removeprefix("<root>|sources|").replace("|", "/")
    names = [Path(name).with_suffix(".o").name.lower() for name in section["files"].split()]
    if any(names.count(name) != 1 for name in rebuilt):
        raise SystemExit(f"GRACESTOP_PATCH_OBJECT_LIST_DRIFT: {section.name}")
    objects = [rebuilt.get(name, directory / name) for name in names]
    if not all(obj.is_file() for obj in objects):
        raise SystemExit(f"GRACESTOP_PATCH_OBJECT_MISSING: {section.name}")
    return [str(obj) for obj in objects]


def _relink(root: Path, build: Path, temp: Path) -> None:
    modules = configparser.ConfigParser()
    modules.read(root / "sources/telemac2d/telemac2d.cmdf")
    recipe = build / "obj/telemac2d/telemac2d.cmdo"
    compile_args = shlex.split(recipe.read_text().replace("[root]", str(root)))
    if compile_args[:2] != ["mpif90", "-c"] or compile_args[-1] != "<f95name>":
        raise SystemExit("GRACESTOP_PATCH_COMPILER_DRIFT")
    config = configparser.ConfigParser()
    config.read(os.environ["SYSTELCFG"])
    flags = config["general"]["fflags_gfo"]
    link_args = shlex.split(config["gnu.shared"]["cmd_lib"].replace("[fflags_gfo]", flags))
    if link_args[-3:] != ["-o", "<libname>", "<objs>"]:
        raise SystemExit("GRACESTOP_PATCH_LINKER_DRIFT")
    recipe = build / "lib/telemac2d.cmdx"
    exe_args = shlex.split(recipe.read_text().replace("[root]", str(root))
                           .replace("[libs_all]", config["general"]["libs_all"]))
    if exe_args.count("<exename>") != 1 or exe_args.count("<objs>") != 1 or exe_args[0] != "mpif90":
        raise SystemExit("GRACESTOP_PATCH_EXECUTABLE_RECIPE_DRIFT")

    sources = root / "sources"
    special = sources / "utils/special/gracestop.f"
    fe = sources / "telemac2d/telemac2d.F"
    fv = sources / "telemac2d/telemac2d_fv.F"
    replacements = {
        special: {
            _FLAG: _FLAG + "      LOGICAL, VOLATILE, PRIVATE :: STOP_PENDING = .FALSE.\n",
            _SIGNAL: "      INTEGER, PARAMETER :: SIGUSR1=10\n",
            _HANDLER: "        STOP_PENDING = .TRUE.\n",
            _TRAP: _AGREEMENT,
        },
        fe: {},
        fv: {_FV_STOP: _FV_FINAL_FRAME},
    }
    rebuilt = {}
    for path, edits in replacements.items():
        patched = temp / path.name
        patched.write_text(_patched_source(path, edits))
        obj = patched.with_suffix(".o")
        subprocess.run([*compile_args[:-1], str(patched), "-o", str(obj)], cwd=temp, check=True)
        rebuilt[obj.name] = obj

    special_objects = _objects(build, modules["special"], {"gracestop.o": rebuilt.pop("gracestop.o")})
    telemac_objects = _objects(build, modules["telemac2d"], rebuilt)
    special_lib = temp / "libspecial4telemac2d.so"
    telemac_lib = temp / "libtelemac2d.so"
    exe = temp / "telemac2d"
    for output, objects in ((special_lib, special_objects), (telemac_lib, telemac_objects)):
        subprocess.run([*link_args[:-3], _LIB_RPATH, "-o", str(output), *objects], check=True)
    exe_args[exe_args.index("<exename>")] = str(exe)
    index = exe_args.index("<objs>")
    exe_args[index:index + 1] = telemac_objects
    exe_args[1:1] = [f"-L{temp}", _EXE_RPATH]
    subprocess.run(exe_args, check=True)

    for library in (special_lib, telemac_lib):
        library.replace(build / "lib" / library.name)
    exe.replace(build / "bin" / exe.name)


def main() -> None:
    started = monotonic()
    root = Path(os.environ["HOMETEL"])
    build = root / "builds" / "gnu.shared"
    with TemporaryDirectory(dir=build) as temp:
        _relink(root, build, Path(temp))
    print(f"TELEMAC-2D GRACESTOP relinked in {monotonic() - started:.2f} s")


if __name__ == "__main__":
    main()
