"""Atomic-tool registration metadata.

Every tool that may issue a network call declares one ``AtomicToolMetadata`` at
registration, and a misconfigured one raises at construction - before the tool
is reachable at all. ``ttl_class`` is declared by the tool, never judged by a
model, and no cost or latency-estimate field lives here.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .common import ContractModel
from .gate_spec import GateKind, GateSpec, LeverSpec

__all__ = [
    "TTLClass",
    "TTL_CLASSES",
    "EngineTier",
    "AtomicToolMetadata",
    "GateKind",
    "GateSpec",
    "LeverSpec",
]


TTLClass = Literal["static-30d", "semi-static-7d", "dynamic-1h", "live-no-cache"]

TTL_CLASSES: tuple[str, ...] = (
    "static-30d",
    "semi-static-7d",
    "dynamic-1h",
    "live-no-cache",
)


#: A session tool or a model template.
EngineTier = Literal["general", "template"]

class AtomicToolMetadata(ContractModel):
    """Cache-shim metadata for one atomic tool's registration.
    Registration is REFUSED when this is missing, incomplete, or fails the
    cross-field validator - so a misconfigured tool never reaches the wire.
    """

    name: str = Field(min_length=1)
    #: ``"live-no-cache"`` is reserved for the uncacheable-by-construction set: interactive solicitation,
    #: envelope emission, persistence writes, solver dispatch.
    ttl_class: TTLClass
    #: The cache layout prefix; required when cacheable.
    source_class: str | None = None
    #: Derived from ``ttl_class``: every class but ``live-no-cache`` is cached; stated, it must agree.
    cacheable: bool | None = None

    payload_mb_estimator_name: str | None = Field(
        default=None,
        description=(
            "Optional reference (Python identifier) to a callable in the tool "
            "module's ``__init__`` that estimates expected payload MB given "
            "the tool's args. The callable signature is "
            "``estimate_payload_mb(**args) -> float``. The chat-warning system "
            "(``tool-payload-warning`` envelope) reads this metadata to decide "
            "when to gate a large fetch behind explicit user confirmation."
        ),
    )

    engine: str | None = Field(default=None, description="Owning engine slug, when declared.")
    tier: EngineTier = Field(default="general", description="A general tool or a template.")

    # A consequential run or heavy fetch declares its confirm gate here; presence is the one membership signal. None is un-gated.
    gate_spec: GateSpec | None = Field(
        default=None,
        description=(
            "Declared confirm gate. Presence is the server gate engine's "
            "membership signal; names the pure estimate/pin providers + the card's "
            "levers. None (default) for every un-gated tool."
        ),
    )

    @model_validator(mode="after")
    def _validate_cacheable_consistency(self) -> AtomicToolMetadata:
        if self.cacheable is None:
            object.__setattr__(self, "cacheable",
                               self.ttl_class != "live-no-cache")
            return self
        """A cacheable tool must name a source class and must not be live-only:
        the first cannot build a cache key, the second would never hit. An
        uncacheable tool must be live-only, or the cache appears to be in play.
        """
        if self.cacheable:
            if self.ttl_class == "live-no-cache":
                raise ValueError(
                    "cacheable=True is inconsistent with ttl_class='live-no-cache'; "
                    "a cacheable tool must declare static-30d / semi-static-7d / dynamic-1h."
                )
            if not self.source_class:
                raise ValueError(
                    "cacheable=True requires a non-empty source_class "
                    "(used as the <source-class> prefix in cache/<source-class>/<hash>.<ext>)."
                )
        else:
            if self.ttl_class != "live-no-cache":
                raise ValueError(
                    f"cacheable=False requires ttl_class='live-no-cache'; "
                    f"got ttl_class={self.ttl_class!r}."
                )
        return self
