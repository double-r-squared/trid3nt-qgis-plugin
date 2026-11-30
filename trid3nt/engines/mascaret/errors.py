"""Typed failures raised by the MASCARET engine."""

from trid3nt.runtime import DeclarativeError


class MascaretError(DeclarativeError):
    """An error dispatching or solving a staged MASCARET case."""

    error_code = "MASCARET_RUN_FAILED"
