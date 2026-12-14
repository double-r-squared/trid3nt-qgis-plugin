"""The one gate on the wire: a question with options and the warnings above it, and the answer that closes it.

The server parks on a ``gate-request`` until a ``gate-answer`` carrying the same ``gate_id`` returns; no answer, no
proceed. An answer is exactly one of the request's options.
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field, model_validator

from .common import ContractModel, ULIDStr

__all__ = ["GateAnswerPayload", "GateRequestPayload", "GateWarning"]


class GateWarning(ContractModel):
    """Something noticed on the way to the gate: shown above the question, never a reason to stop."""

    text: str = Field(min_length=1, max_length=1000)
    hint: str | None = Field(default=None, max_length=500)


class GateRequestPayload(ContractModel):
    """``gate-request``: a question the person answers yes/no or by one of a list."""

    MESSAGE_TYPE: ClassVar[str] = "gate-request"

    envelope_type: Literal["gate-request"] = "gate-request"
    gate_id: ULIDStr
    question: str = Field(min_length=1, max_length=4000)
    #: The answers on offer: ``["yes", "no"]``, or a ranked list the person chooses from.
    options: list[str] = Field(min_length=1, max_length=50)
    warnings: list[GateWarning] = Field(default_factory=list)
    #: Gate validity in seconds from the request; expiry is a typed timeout, never a silent yes.
    ttl_seconds: int = Field(default=300, ge=1)

    @model_validator(mode="after")
    def _validate_options_unique(self) -> "GateRequestPayload":
        """A duplicated option would render two identical buttons."""
        if len(self.options) != len(set(self.options)):
            raise ValueError(f"options must be unique; got {self.options!r}")
        return self


class GateAnswerPayload(ContractModel):
    """``gate-answer``: the reply that closes a paused gate; ``answer`` is one of the request's options."""

    MESSAGE_TYPE: ClassVar[str] = "gate-answer"

    envelope_type: Literal["gate-answer"] = "gate-answer"
    gate_id: ULIDStr
    answer: str = Field(min_length=1)
