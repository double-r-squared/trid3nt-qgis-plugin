"""A template is one yaml document; every one expands and loads through the same rule set."""

from __future__ import annotations

import ast

import pytest
import yaml

from trid3nt.assist.expansion import expand
from trid3nt.entry_rows import FILE_TEMPLATES
from trid3nt.templates import document, source
from trid3nt_contracts.template_file import TemplateFile

_FIVE = ("telemac_rain_on_grid", "modflow_water_table", "telemac_dye_release",
         "telemac_sediment_plume", "telemac_micropollutant_release")


def test_the_migrated_templates_are_exactly_the_yaml_files():
    assert set(FILE_TEMPLATES) == set(_FIVE)
    for name, path in FILE_TEMPLATES.items():
        assert path.suffix == ".yaml" and path.stem == name
        assert [p.name for p in path.parent.glob(f"{name}*")] == [path.name]


@pytest.mark.parametrize("name", _FIVE)
def test_every_yaml_expands_into_flat_statements_and_registers(name):
    from trid3nt.templates import get

    text = source(name).decode()
    tree = ast.parse(text)
    assert not any(isinstance(node, (ast.If, ast.For, ast.While, ast.FunctionDef)) for node in tree.body)
    assert "globals" not in text
    workflow = get(name).fn.workflow
    assert workflow.name == name and workflow.template.__file__ == str(FILE_TEMPLATES[name])


@pytest.mark.parametrize("name", _FIVE)
def test_the_expansion_is_the_one_rule_set_of_the_engines_vocabulary(name):
    doc = document(name)
    interface = __import__("trid3nt.templates", fromlist=["_vocabulary"])._vocabulary(doc.model)
    assert expand(doc, interface).encode() == source(name)


def test_a_name_the_engine_does_not_list_refuses():
    doc = document("telemac_rain_on_grid")
    with pytest.raises(ValueError, match="vocabulary"):
        expand(doc, {})


def test_the_registered_workflow_equals_the_loaded_expansion_of_each_yaml():
    from trid3nt.templates import get
    from trid3nt.workspace.template import load

    for name in _FIVE:
        registered = get(name).fn.workflow
        again = load(source(name), FILE_TEMPLATES[name], name=name)
        assert [(r.name, repr(r.default)) for r in registered.inputs] == [(r.name, repr(r.default)) for r in again.inputs]
        assert repr(registered.template.STEERING.ASSERTED) == repr(again.template.STEERING.ASSERTED)


def test_a_yaml_may_hold_only_values():
    base = yaml.safe_load(FILE_TEMPLATES["telemac_rain_on_grid"].read_text())
    TemplateFile.model_validate(base)
    for bad in ({"inputs": {"x": {"find": {"a": 1}, "call": "f"}}},
                {"keywords": {"1bad": 1}},
                {"composites": {"x": 5}},
                {"outputs": [{"call": "series"}]},
                {"presets": {"X": {"value": 1}}}):
        with pytest.raises(Exception):
            TemplateFile.model_validate({**base, **bad})


def test_no_template_package_holds_plumbing_for_a_migrated_template():
    import pathlib

    root = pathlib.Path(FILE_TEMPLATES["telemac_rain_on_grid"]).parents[1]
    text = "\n".join(p.read_text() for p in root.rglob("*.py"))
    for name in _FIVE:
        assert f'"{name}"' not in text and f"'{name}'" not in text


def test_every_vocabulary_name_resolves_where_it_says():
    import importlib

    from trid3nt.engines.modflow.bare import VOCABULARY as modflow
    from trid3nt.engines.telemac.bare import VOCABULARY as telemac

    for vocabulary in (telemac, modflow):
        for name, module in vocabulary.items():
            assert hasattr(importlib.import_module(module), name), name
