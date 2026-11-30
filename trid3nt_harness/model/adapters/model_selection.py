"""Provider and model selection, independent of any one provider adapter.

Both the provider name and a client-supplied model id are resolved at call
time; nothing here is cached at import.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from trid3nt.settings import startup

@dataclass(frozen=True)
class ModelSettings:
    """Resolved model configuration: the label the turn logs name the
    answering model by."""

    model: str


def model_provider() -> str:
    """The active model provider: the MODEL_PROVIDER setting, which the ``MODEL_PROVIDER`` environment variable overrides."""
    return (str(startup("MODEL_PROVIDER", "MODEL_PROVIDER")) or "openai").strip().lower()


def provider_base_url() -> str:
    """The OpenAI-compatible endpoint: the MODEL_BASE_URL setting, which ``TRID3NT_OPENAI_BASE_URL`` overrides."""
    return str(startup("MODEL_BASE_URL", "TRID3NT_OPENAI_BASE_URL")).strip()


def provider_model() -> str:
    """The default model: the MODEL setting, which ``TRID3NT_OPENAI_MODEL`` overrides."""
    return str(startup("MODEL", "TRID3NT_OPENAI_MODEL")).strip()


def resolve_selected_model(requested: str | None) -> tuple[str | None, str | None]:
    """Validate a requested model id -> ``(effective_id, notice)``.
    An effective id of ``None`` means the server default; any other id passes
    through verbatim, and ``notice`` is set only on a fall-back."""
    # ``"local-default"`` is the client's placeholder for "no explicit choice":
    # not a model id, and it must never reach a provider API.
    if requested is None or requested == "local-default":
        return None, None
    return requested, None
