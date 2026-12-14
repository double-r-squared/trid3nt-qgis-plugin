"""Tidy: format orders a model's declarations without touching anything else; fold swaps held chains for files."""

from __future__ import annotations

import ast

import pytest

from trid3nt import case
from trid3nt.assist.tidy import _order
from trid3nt.errors import DeclarationError
from trid3nt.workspace.lock import Lock

_TEMPLATE = "telemac_dye_release"
_SCRIPT = '''"""A person's note."""
from pathlib import Path
import trid3nt

c = trid3nt.case(Path(__file__).resolve().parent, strict=True)
m = c.model("telemac_dye_release")
# the river discharge
m.discharge = 56.6  # cubic metres per second
shared = 1800
m.level = 0
# the run length
m.DURATION = shared
m.spill_duration_s = 300
print("person line")
m.event_time = "2025-04-01T00:00:00Z"
'''


@pytest.fixture
def held(tmp_path):
    c = case(tmp_path / "tidy")
    model = c.model(_TEMPLATE)
    (c.root / "case.py").write_text(_SCRIPT)
    return model, c.root / "case.py"


def _stripped(text):
    return sorted(ast.dump(stmt) for stmt in ast.parse(text).body)


def test_format_groups_declarations_in_input_order_and_keeps_every_other_line(held):
    model, script = held
    before = script.read_text()
    diff = model.tidy("format")
    after = script.read_text()
    assert diff and _stripped(before) == _stripped(after)
    lines = after.splitlines()
    declared = [i for i, line in enumerate(lines) if line.startswith("m.") ]
    between = [line for line in lines[declared[0]:declared[-1]] if not line.startswith(("m.", "#"))]
    assert not between
    names = [line.split("=")[0].strip()[2:] for line in lines if line.startswith("m.")]
    assert names == sorted(names, key=lambda name: _order(model, name))
    assert "# the river discharge\nm.discharge = 56.6  # cubic metres per second" in after
    assert "# the run length\nm.DURATION = shared" in after
    assert 'print("person line")' in after and "shared = 1800" in after
    assert after.index("shared = 1800") < after.index("m.DURATION = shared")


def test_format_is_idempotent(held):
    model, script = held
    model.tidy("format")
    once = script.read_text()
    assert model.tidy("format") == "" and script.read_text() == once


def test_format_refuses_a_declaration_that_reads_the_model(held):
    model, script = held
    script.write_text(_SCRIPT + "m.level = m.discharge\n")
    with pytest.raises(DeclarationError) as refused:
        model.tidy("format")
    assert refused.value.error_code == "TIDY_ORDER_DEPENDENT"


def test_an_unknown_mode_and_a_missing_script_refuse(held):
    model, script = held
    with pytest.raises(DeclarationError) as refused:
        model.tidy("prettier")
    assert refused.value.error_code == "TIDY_MODE"
    script.unlink()
    with pytest.raises(DeclarationError) as refused:
        model.tidy("format")
    assert refused.value.error_code == "TIDY_NO_SCRIPT"


def test_fold_without_a_plan_refuses_and_changes_nothing(held):
    model, script = held
    with pytest.raises(DeclarationError) as refused:
        model.tidy("fold")
    assert refused.value.error_code == "TIDY_NO_PLAN"
    assert script.read_text() == _SCRIPT


def _lock_chain(root, *, files):
    data = root / "data"
    data.mkdir(exist_ok=True)
    (data / "abc.json").write_text("{}")
    with Lock.edited(root) as lock:
        lock.data["chains"] = {"version": 1, "models": {_TEMPLATE: {
            "slots": {"bed": "bed.fetch.1"},
            "links": {"bed.fetch.1": {"kind": "fetch", "primary": "data/abc.json",
                                      "locations": {"data/abc.json": "data/abc.json"} if files else {},
                                      "files": {"data/abc.json": "0" * 64} if files else {}}}}}}


def test_fold_at_no_held_file_refuses_naming_the_need(held):
    model, script = held
    script.write_text(_SCRIPT + "m.bed = 1\n")
    _lock_chain(script.parent, files=False)
    with pytest.raises(DeclarationError) as refused:
        model.tidy("fold")
    assert refused.value.error_code == "TIDY_NOTHING_HELD" and "RETENTION" in str(refused.value)
    assert not (script.parent / "case.source.py").exists()


def test_fold_keeps_the_original_and_refuses_a_second_fold(held):
    model, script = held
    body = _SCRIPT + "m.bed = 1\n"
    script.write_text(body)
    _lock_chain(script.parent, files=True)
    object.__setattr__(model, "_chains", {"bed": type("L", (), {"form": None})()})
    model.tidy("fold")
    assert (script.parent / "case.source.py").read_text() == body
    assert "m.bed = 'data/abc.json'" in script.read_text()
    with pytest.raises(DeclarationError) as refused:
        model.tidy("fold")
    assert refused.value.error_code == "TIDY_SOURCE_HELD"
