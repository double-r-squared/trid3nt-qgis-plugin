"""The OpenQuake wrapper: its dictionary directory and the filled sheet a run holds."""

from __future__ import annotations

from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from ....runtime.module import Module

__all__ = ["OpenquakeModule", "module_input_dir"]


def module_input_dir() -> Path:
    """Where the committed module input lives."""
    return Path(__file__).resolve().parent / "module_input"


class OpenquakeModule(Module):
    """The OpenQuake wrapper: its dictionary and the registry of exposed bodies."""

    @classmethod
    def dictionary_dir(cls) -> Path:
        return module_input_dir()

    @classmethod
    def wrapper_for(cls, module: str) -> type:
        from . import wrapper_for

        return wrapper_for(module)

    @classmethod
    def sheet(cls, filled: dict[str, Any], files: dict[str, Any], run: Mapping[str, Any]) -> Any:
        """The filled job a body's slots make, held immutable; the files it names are the authoring's to write."""
        from ....runtime.sheet import Sheet

        return Sheet(body=cls, filled=MappingProxyType(filled),
                     files=MappingProxyType(files), run=MappingProxyType(run))
