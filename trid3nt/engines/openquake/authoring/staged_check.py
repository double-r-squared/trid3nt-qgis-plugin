"""The staged run directory checked against itself: the job.ini is there and every file it names is staged."""

from __future__ import annotations

import configparser
from pathlib import Path
from typing import Any

from ..errors import OpenquakeError

__all__ = ["check_staged_run"]


def check_staged_run(rundir: Path, *, steering: str, **_: Any) -> None:
    """Refuse a job whose ``*_file`` keyword names a file the run directory does not hold."""
    from ..modules import OQ

    path = Path(rundir) / steering
    if not path.is_file():
        raise OpenquakeError(f"{steering} is not in the run directory.", error_code="OPENQUAKE_JOB_MISSING")
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read(path, encoding="utf-8")
    named = {key: value for section in parser.sections() for key, value in parser.items(section)}
    for identifier, slot in OQ.MODULE_INPUT.items():
        if slot.is_file and identifier in named and not (Path(rundir) / named[identifier]).is_file():
            raise OpenquakeError(f"{identifier} names {named[identifier]!r}, which is not in the run directory: stage it as a file of the run.",
                                 error_code="OPENQUAKE_FILE_UNSTAGED")
