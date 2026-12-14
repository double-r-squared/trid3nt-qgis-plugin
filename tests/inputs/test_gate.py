"""The one gate: yes/no or one of a list, warnings fed forward, and who answers (a host, AUTO, or nobody)."""

from __future__ import annotations

import asyncio
import logging

import pytest

from trid3nt.errors import DeclarationError
from trid3nt.inputs import review
from trid3nt.inputs.review import Caution, confirm_run, gate, take_warnings, unattended, warn


@pytest.fixture(autouse=True)
def _no_host(monkeypatch):
    monkeypatch.setattr(review, "_HOST", {})
    token = review.bind_warnings()
    yield
    review.unbind_warnings(token)


def _host(answers: list[str], seen: list):
    async def show(question, options, warnings):
        seen.append((question, options, tuple(warnings)))
        return answers.pop(0)

    review.register_gate(show=show)


def test_a_host_answers_and_sees_the_warnings_fed_forward_since_the_last_gate() -> None:
    seen: list = []
    _host(["no"], seen)
    warn("the datum moved", hint="state another in case.py")
    assert asyncio.run(gate("Run it?", warnings=[Caution("about 80 MB")])) == "no"
    question, options, warnings = seen[0]
    assert (question, options) == ("Run it?", ("yes", "no"))
    assert [w.text for w in warnings] == ["the datum moved", "about 80 MB"]
    assert warnings[0].hint == "state another in case.py"
    assert take_warnings() == ()


def test_a_warning_never_stops_anything_and_the_same_text_shows_once() -> None:
    warn("one")
    warn("one")
    assert [c.text for c in take_warnings()] == ["one"]


def test_auto_answers_yes_no_gates_yes_without_the_host(user_settings) -> None:
    user_settings(AUTO=True)
    seen: list = []
    _host(["no"], seen)
    assert asyncio.run(gate("Run it?")) == "yes"
    assert not seen


def test_auto_never_answers_a_choice_or_an_always_gate(user_settings) -> None:
    user_settings(AUTO=True)
    seen: list = []
    _host(["2. b", "no"], seen)
    assert asyncio.run(gate("Which?", ["1. a", "2. b"])) == "2. b"
    assert asyncio.run(gate("Set it?", always=True)) == "no"


def test_a_choice_with_no_host_refuses_with_its_options_and_the_line() -> None:
    with pytest.raises(DeclarationError) as refused:
        asyncio.run(gate("Which template?", ["1. a", "2. b"], line="the c.model line of case.py"))
    assert refused.value.error_code == "GATE_ANSWER_REQUIRED"
    assert "1. a, 2. b" in refused.value.hint and "the c.model line of case.py" in refused.value.hint


def test_unattended_is_never_shown_a_gate_but_yes_no_is_yes() -> None:
    seen: list = []
    _host(["no"], seen)
    with unattended():
        assert asyncio.run(gate("Run it?")) == "yes"
        with pytest.raises(DeclarationError):
            asyncio.run(gate("Which?", ["1. a", "2. b"]))
    assert not seen


def test_an_answer_outside_the_options_refuses() -> None:
    _host(["3. c"], [])
    with pytest.raises(DeclarationError) as refused:
        asyncio.run(gate("Which?", ["1. a", "2. b"]))
    assert refused.value.error_code == "GATE_ANSWER_UNKNOWN"


def test_the_run_gate_is_the_yes_with_no_host_and_logs_its_warnings(caplog) -> None:
    warn("a mesh of 40000 nodes")
    with caplog.at_level(logging.WARNING, logger="trid3nt.inputs.review"):
        asyncio.run(confirm_run("Run it?", details=["a = 1"]))
    assert "a mesh of 40000 nodes" in caplog.text


def test_the_run_gate_with_a_host_proceeds_on_yes_and_refuses_on_no(user_settings) -> None:
    seen: list = []
    _host(["yes", "no"], seen)
    asyncio.run(confirm_run("Run it?", details=["a = 1", "b = 2"]))
    assert seen[0][0] == "Run it?\n- a = 1\n- b = 2"
    with pytest.raises(DeclarationError) as refused:
        asyncio.run(confirm_run("Run it?"))
    assert refused.value.error_code == "USER_INPUT_CANCELLED"


def test_what_the_cut_covers_is_a_warning_shown_with_the_next_gate_and_stated_once():
    from trid3nt.inputs.run_notes import bind_coverage, cut_coverage, drain_coverage

    token = bind_coverage()
    try:
        cut_coverage("Over the WATER the bed is measured by fetch_gebco 70.0%, and 30.0% of it by nothing.")
        cut_coverage("Over the WATER the bed is measured by fetch_gebco 70.0%, and 30.0% of it by nothing.")
    finally:
        drain_coverage(token)
    assert [caution.text[:15] for caution in take_warnings()] == ["Over the WATER "]
