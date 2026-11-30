"""Typed errors for the Pelicun engine."""

from trid3nt.errors import DeclarativeError


class PelicunError(DeclarativeError):
    """The worker could not complete a Pelicun assessment."""

    error_code = "PELICUN_FAILED"
