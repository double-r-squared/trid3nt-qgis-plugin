"""Dispatch-guard hardening: each guard fires, does not over-fire, and can be off.

A string arg failing a ``Literal`` schema is fuzzy-corrected above a cutoff and
left to the typed-error path below it. After a geocode, a call whose bbox
intersects neither the geocoded bbox nor the active AOI gets an advisory warning
that never blocks. The fetch reuse short-circuit has a kill-switch."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal
from unittest.mock import patch

import pytest

from trid3nt_server import server as agent_server
from trid3nt import tools as agent_tools
from trid3nt_harness.model.adapters.model_selection import ModelSettings
from trid3nt_harness.tools.tool_arg_normalizer import (
    fuzzy_correct_enum_args,
    normalize_args,
)
from trid3nt.tools import RegisteredTool
from trid3nt.render.uri_registry import reset_uri_registries_for_tests
from trid3nt_contracts import new_ulid
from trid3nt_contracts.execution import LayerURI
from trid3nt_contracts.tool_registry import AtomicToolMetadata




def _enum_fn(
    style: Literal["flood_depth", "ndvi", "truecolor"],
    mode: Literal["fast", "full"] | None = None,
    bbox: list | None = None,
):
    """Stub tool fn with Literal params for the normalizer tests."""


def test_enum_fuzzy_fires_on_near_miss(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args(
        "stub_tool", {"style": "truecolour", "bbox": [0, 0, 1, 1]}, _enum_fn
    )
    assert out["style"] == "truecolor"
    assert out["bbox"] == [0, 0, 1, 1]


def test_enum_fuzzy_fires_on_case_and_separator(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args("stub_tool", {"style": "Flood-Depth"}, _enum_fn)
    assert out["style"] == "flood_depth"
    out = normalize_args("stub_tool", {"mode": "FULL"}, _enum_fn)
    assert out["mode"] == "full"


def test_enum_fuzzy_no_fire_below_cutoff(monkeypatch):
    """A genuinely-wrong value stays put -- the tool's typed error owns it."""
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args(
        "stub_tool", {"style": "population_density"}, _enum_fn
    )
    assert out["style"] == "population_density"


def test_enum_fuzzy_no_fire_on_exact_value(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    out = normalize_args("stub_tool", {"style": "ndvi"}, _enum_fn)
    assert out["style"] == "ndvi"


def test_enum_fuzzy_kill_switch(monkeypatch):
    monkeypatch.setenv("TRID3NT_ENUM_FUZZY", "0")
    out = normalize_args("stub_tool", {"style": "truecolour"}, _enum_fn)
    assert out["style"] == "truecolour"


def test_enum_fuzzy_ignores_non_literal_params(monkeypatch):
    monkeypatch.delenv("TRID3NT_ENUM_FUZZY", raising=False)
    # bbox has no Literal choices -- untouched even though it's a string.
    out = fuzzy_correct_enum_args("stub_tool", {"bbox": "0,0,1,1"}, _enum_fn)
    assert out["bbox"] == "0,0,1,1"



_GEOCODED = [-82.6, 27.9, -82.3, 28.1]  # Tampa-ish
