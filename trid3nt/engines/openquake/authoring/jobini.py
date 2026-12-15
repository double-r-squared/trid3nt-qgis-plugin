"""The job.ini a run's keywords are written as.

The engine reads every section of the file as one table of keywords, so the file holds one section. A value is
written as the engine's own validators read it: a logical as ``true``/``false``, a list comma separated, a
dictionary as the Python literal the engine evaluates.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..errors import OpenquakeError

__all__ = ["JOB", "serialize"]

#: The one section the file is written under.
JOB = "job"


def _text(identifier: str, value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ", ".join(_text(identifier, item) for item in value)
    if isinstance(value, Mapping):
        return repr(dict(value))
    if value is None:
        raise OpenquakeError(f"{identifier} is stated as nothing, which a job.ini cannot carry.",
                             error_code="OPENQUAKE_KEYWORD_EMPTY")
    text = str(value)
    if "\n" in text:
        raise OpenquakeError(f"{identifier} carries a line break, which would end its job.ini line.",
                             error_code="OPENQUAKE_KEYWORD_BREAK")
    return text


def serialize(keywords: Mapping[str, Any]) -> str:
    """The keywords, by identifier, as the text of one job.ini."""
    lines = [f"[{JOB}]"]
    lines += [f"{identifier} = {_text(identifier, value)}" for identifier, value in keywords.items()]
    return "\n".join(lines) + "\n"
