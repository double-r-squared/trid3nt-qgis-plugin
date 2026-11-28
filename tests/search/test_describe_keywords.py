"""``describe_keywords``: the read over any carried module's dictionary.

The keyword surface is larger than any docstring budget, so what is checked is
that a question in WORDS reaches the keyword that answers it, that the answer
carries the dictionary's own help, choices and default, and that it decides
nothing. ASCII only."""

from __future__ import annotations

import pytest

from trid3nt.tools.search.describe_keywords.describe_keywords import (
    DescribeKeywordsError,
    describe_keywords,
)


def _keywords(answer) -> dict:
    return {row["keyword"]: row
            for section in answer["matches"] for row in section["keywords"]}


def test_template_input_lookup_returns_the_full_description():
    from trid3nt.tools import TOOL_REGISTRY

    row = TOOL_REGISTRY["calibrate"].fn.workflow.input("parameters")
    answer = describe_keywords(template="calibrate", keyword="parameters")
    assert answer["entry"]["help"] == row.doc_line
    assert "variogram" in answer["entry"]["help"]


def test_a_question_in_words_reaches_the_keyword_that_answers_it():
    for query, wanted in (
        ("what governs the bottom friction", "LAW OF BOTTOM FRICTION"),
        ("graphic printout period", "GRAPHIC PRINTOUT PERIOD"),
        ("turbulence model", "TURBULENCE MODEL"),
        ("tidal flats", "TIDAL FLATS"),
        ("how long does the simulation run", "DURATION"),
    ):
        found = _keywords(describe_keywords(module="telemac2d", query=query))
        assert wanted in found, f"{query!r} did not surface {wanted!r}: {list(found)}"


def test_a_match_carries_the_dictionary_s_own_help_choices_and_default():
    row = _keywords(describe_keywords(
        module="telemac2d", query="law of bottom friction"))["LAW OF BOTTOM FRICTION"]
    assert "friction" in row["help"].lower()
    assert row["choices"]["4"] == "MANNING"
    assert row["type"] == "INTEGER"
    # The dictionary answers this keyword for nobody, and the row says so rather
    # than rendering an engine default that does not exist.
    assert row["engine_default"] is None and row["open"] is True


def test_a_defaulted_keyword_states_the_value_the_engine_will_use():
    row = _keywords(describe_keywords(
        module="telemac2d", query="maximum number of friction domains"))[
            "MAXIMUM NUMBER OF FRICTION DOMAINS"]
    assert row["engine_default"] == 10
    assert "open" not in row


def test_a_match_carries_the_unit_and_range_the_bounds_sidecar_states():
    row = _keywords(describe_keywords(
        module="telemac2d", query="how long does the simulation run"))["DURATION"]
    assert row["unit"] == "s"
    assert row["bounds"] == [60.0, 25920000.0]
    # A keyword no sidecar row bounds stays silent about it rather than inventing a range.
    assert "bounds" not in _keywords(describe_keywords(
        module="telemac2d", query="law of bottom friction"))["LAW OF BOTTOM FRICTION"]


def test_the_same_question_is_answered_the_same_way_twice():
    first = describe_keywords(module="telemac2d", query="advection scheme")
    assert first == describe_keywords(module="telemac2d", query="advection scheme")


def test_an_empty_query_returns_the_section_index_and_not_the_whole_dictionary():
    answer = describe_keywords(module="telemac2d")
    assert answer["keyword_count"] == 376
    assert sum(row["keywords"] for row in answer["sections"]) == 376
    assert "matches" not in answer
    assert "telemac3d" in answer["modules"]


def test_every_exposed_module_answers_a_question_of_its_own():
    for module, query, wanted in (
        ("telemac3d", "how many vertical levels", "NUMBER OF HORIZONTAL LEVELS"),
        ("artemis", "wave period", "WAVE PERIOD"),
        ("waqtel", "water temperature", "WATER TEMPERATURE"),
        ("gaia", "hindered settling", "HINDERED SETTLING"),
        ("tomawac", "wind generation", "WIND GENERATION"),
        ("gwf", "specific discharge", "SAVE_SPECIFIC_DISCHARGE"),
        ("gwt", "advective transport scheme", "SCHEME"),
        ("gwe", "specific heat of water", "HEAT_CAPACITY_WATER"),
        ("geoclaw", "manning friction coefficient", "GEO_MANNING_COEFFICIENT"),
        ("geoclaw", "maximum refinement levels", "AMR_AMR_LEVELS_MAX"),
        ("pestpp", "number of realizations", "ies_num_reals"),
        ("epanet", "how long does the simulation run", "DURATION"),
        ("epanet", "pressure driven demand model", "DEMAND MODEL"),
    ):
        found = _keywords(describe_keywords(module=module, query=query))
        assert wanted in found, f"{module}/{query!r}: {list(found)}"


def test_the_limit_is_the_caller_s_and_is_clamped():
    assert sum(len(s["keywords"]) for s in describe_keywords(
        module="telemac2d", query="friction", limit=3)["matches"]) == 3
    assert sum(len(s["keywords"]) for s in describe_keywords(
        module="telemac2d", query="friction", limit=999)["matches"]) <= 50


def test_a_module_with_no_catalog_refuses_naming_the_ones_there_are():
    with pytest.raises(DescribeKeywordsError) as caught:
        describe_keywords(module="sisyphe", query="friction")
    assert caught.value.error_code == "UNKNOWN_MODULE"
    assert "telemac2d" in str(caught.value)


def _carried() -> list[str]:
    from trid3nt.tools.search.describe_keywords.describe_keywords import (
        _carried as carried)

    return sorted(carried())


def test_an_empty_module_lists_every_carried_dictionary():
    listed = {row["module"]: row["keyword_count"]
              for row in describe_keywords()["modules"]}
    assert sorted(listed) == _carried()
    assert {"telemac2d", "telemac3d", "khione", "tomawac", "gaia",
            "artemis", "waqtel", "gwf", "gwt", "gwe", "geoclaw"} <= set(listed)
    assert all(count > 0 for count in listed.values())


def test_describing_a_keyword_of_every_carried_module_returns_its_entry():
    """Each carried module's FIRST dictionary keyword, asked by its exact
    name, comes back as that dictionary's own entry - no module is special."""
    from trid3nt.workflows.runtime.module import load_module_input
    from trid3nt.tools.search.describe_keywords.describe_keywords import (
        _carried as carried)

    for module, directory in carried().items():
        slot = next(iter(load_module_input(
            module, directory=directory).values()))
        answer = describe_keywords(module=module, keyword=slot.keyword.lower())
        assert answer["module"] == module
        assert answer["entry"]["keyword"] == slot.keyword
        assert answer["entry"]["help"] == slot.desc
        assert answer["entry"]["type"] == slot.type


def test_a_modflow_entry_carries_its_help_and_required_mark():
    entry = describe_keywords(
        module="gwf", keyword="WEL_STRESS_PERIOD_DATA")["entry"]
    assert entry["type"] == "STRUCT"
    assert entry["open"] is True and entry["required"] is True


def test_a_modflow_choice_carries_the_dictionary_s_own_spellings():
    entry = describe_keywords(
        module="gwf", keyword="NPF_ALTERNATIVE_CELL_AVERAGING")["entry"]
    assert entry["choices"] == ["logarithmic", "amt-lmk", "amt-hmk"]
    assert entry["engine_default"] is None and entry["open"] is True


def test_a_geoclaw_entry_carries_its_required_mark_and_bound():
    entry = describe_keywords(module="geoclaw", keyword="CLAW_TFINAL")["entry"]
    assert entry["type"] == "REAL"
    assert entry["open"] is True and entry["required"] is True
    bounded = describe_keywords(
        module="geoclaw", keyword="AMR_AMR_LEVELS_MAX")["entry"]
    assert bounded["bounds"] == [1.0, 10.0]
    assert bounded["engine_default"] == 1


def test_a_keyword_is_reached_by_its_identifier_too():
    answer = describe_keywords(
        module="khione", keyword="NUMBER_OF_CLASSES_FOR_SUSPENDED_FRAZIL_ICE")
    assert answer["entry"]["keyword"] == "NUMBER OF CLASSES FOR SUSPENDED FRAZIL ICE"


def test_a_keyword_the_dictionary_spells_with_a_trailing_space_is_still_reached():
    answer = describe_keywords(
        module="khione", keyword="THERMAL CONDUCTIVITY BETWEEN WATER AND FRAZIL")
    assert answer["entry"]["keyword"].strip() == (
        "THERMAL CONDUCTIVITY BETWEEN WATER AND FRAZIL")


def test_an_unknown_keyword_is_refused_with_the_nearest_spellings():
    with pytest.raises(DescribeKeywordsError) as caught:
        describe_keywords(module="telemac2d", keyword="LAW OF BOTOM FRICTION")
    assert caught.value.error_code == "UNKNOWN_KEYWORD"
    assert "LAW OF BOTTOM FRICTION" in str(caught.value)


def test_the_tool_is_registered_read_only_and_reaches_the_retrieval_pool():
    import trid3nt_server.main as main

    main._import_tools_registry()
    from trid3nt.tools import TOOL_REGISTRY

    entry = TOOL_REGISTRY["describe_keywords"]
    assert entry.metadata.read_only_hint is True
    assert entry.metadata.destructive_hint is False
    assert getattr(entry.metadata, "tier", "general") != "internal"


def test_every_corpus_phrasing_surfaces_the_tool_model_free():
    """The new-tool law: the phrasings a practitioner would use reach it through
    the hashed, model-free retrieval path, not only through a dense index."""
    import yaml

    import trid3nt_server.main as main
    from trid3nt.tools.search.describe_keywords.describe_keywords import (
        __file__ as here)
    from trid3nt_harness.tools.search.tool_retrieval import retrieve_visible_tools

    main._import_tools_registry()
    from pathlib import Path

    corpus = yaml.safe_load(
        (Path(here).parent / "corpus.yaml").read_text())["describe_keywords"]
    missed = [q for q in corpus
              if "describe_keywords" not in retrieve_visible_tools(q, None, 8)]
    assert not missed, f"corpus phrasings that do not surface the tool: {missed}"


def test_a_list_of_keywords_is_answered_in_one_call_an_unknown_one_named_beside():
    answer = describe_keywords(module="telemac2d", keyword=[
        "LAW OF BOTTOM FRICTION", "DURATION", "LAW OF BOTTOM FRICTON"])
    assert [row["keyword"] for row in answer["entries"]] == [
        "LAW OF BOTTOM FRICTION", "DURATION"]
    assert len(answer["unknown"]) == 1 and "FRICTON" in answer["unknown"][0]
    with pytest.raises(DescribeKeywordsError) as refused:
        describe_keywords(module="telemac2d", keyword=["NO SUCH KEY"])
    assert refused.value.error_code == "UNKNOWN_KEYWORD"


def test_a_list_of_questions_is_answered_each_apart_in_one_call():
    answer = describe_keywords(module="telemac2d", query=[
        "bottom friction", "turbulence model"])
    assert [a["query"] for a in answer["answers"]] == ["bottom friction",
                                                       "turbulence model"]
    assert "LAW OF BOTTOM FRICTION" in _keywords(answer["answers"][0])
    assert "TURBULENCE MODEL" in _keywords(answer["answers"][1])


def test_the_model_reads_a_question_s_matches_whole_not_their_keys():
    """The result reaches the model as rows it can read, never as collapsed keys."""
    import json

    from trid3nt_harness.model.adapters.adapter import summarize_tool_result

    seen = json.dumps(summarize_tool_result("describe_keywords", describe_keywords(
        module="telemac2d", query="bottom friction", limit=3)))
    assert "LAW OF BOTTOM FRICTION" in seen and "dict keys=" not in seen
