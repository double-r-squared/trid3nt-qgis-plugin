"""The session processing pair.

A registered tool that runs in the user's QGIS session is a ``processing-request`` the plugin runs and answers with
``processing-response``.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import Field, model_validator

from .common import ContractModel, ULIDStr

__all__ = [
    "ProcessingKind",
    "ProcessingRequestPayload",
    "ProcessingResponsePayload",
    "PROCESSING_AGENT_TO_CLIENT_PAYLOADS",
    "PROCESSING_CLIENT_TO_AGENT_PAYLOADS",
]

#: What the session runs: a Processing algorithm over named canvas layers.
ProcessingKind = Literal["algorithm"]


class ProcessingRequestPayload(ContractModel):
    """``processing-request``: one thing for the session to run, agent -> client.
    An ``algorithm`` request names a Processing algorithm id and its parameters
    (canvas layers by name)."""

    MESSAGE_TYPE: ClassVar[str] = "processing-request"

    request_id: ULIDStr
    kind: ProcessingKind
    algorithm: str | None = Field(default=None, min_length=1, max_length=200)
    #: Processing parameters; a layer is named by its canvas name.
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _kind_carries_its_body(self) -> "ProcessingRequestPayload":
        if self.kind == "algorithm" and not self.algorithm:
            raise ValueError("an algorithm request names its algorithm")
        return self


class ProcessingResponsePayload(ContractModel):
    """``processing-response``: what the session produced, client -> agent.
    ``status`` is the honest terminal outcome; ``result`` is the layer summary
    of an algorithm's output."""

    MESSAGE_TYPE: ClassVar[str] = "processing-response"

    request_id: ULIDStr
    status: Literal["ok", "error"]
    result: dict[str, Any] | None = None
    error: str | None = Field(default=None, max_length=16 * 1024)
    error_code: str | None = Field(default=None, max_length=100)
    stdout: str = Field(default="", max_length=16 * 1024)


PROCESSING_AGENT_TO_CLIENT_PAYLOADS: dict[str, type[ContractModel]] = {
    ProcessingRequestPayload.MESSAGE_TYPE: ProcessingRequestPayload,
}

PROCESSING_CLIENT_TO_AGENT_PAYLOADS: dict[str, type[ContractModel]] = {
    ProcessingResponsePayload.MESSAGE_TYPE: ProcessingResponsePayload,
}
