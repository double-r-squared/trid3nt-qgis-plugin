"""The run gate is the yes in the SDK and a question in chat, with the same warnings."""

from __future__ import annotations

import asyncio

from trid3nt.inputs import review

def test_the_run_gate_is_the_yes_in_the_sdk_and_a_question_in_chat_with_the_same_warnings(monkeypatch, tmp_path, caplog):
    import logging

    asked = []

    async def person(question, options, warnings):
        asked.append((question, options, [caution.text for caution in warnings]))
        return "yes"

    def run_it():
        token = review.bind_warnings()
        try:
            review.warn("telemac_dye_release: about 80 MB to fetch.", hint="A smaller bbox fetches less.")
            asyncio.run(review.confirm_run("Run telemac_dye_release?", details=["mesh_resolution_m = 40.0"]))
        finally:
            review.unbind_warnings(token)

    monkeypatch.setattr(review, "_HOST", {"show": person})
    run_it()
    assert asked == [("Run telemac_dye_release?\n- mesh_resolution_m = 40.0", ("yes", "no"),
                      ["telemac_dye_release: about 80 MB to fetch."])]

    monkeypatch.setattr(review, "_HOST", {})
    with caplog.at_level(logging.WARNING, logger="trid3nt.inputs.review"):
        run_it()
    assert "telemac_dye_release: about 80 MB to fetch." in caplog.text
    assert "A smaller bbox fetches less." in caplog.text
