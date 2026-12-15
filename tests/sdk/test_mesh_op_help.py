"""help answers for every mesh operation and every mesh template: description, parameters, a worked call."""

from __future__ import annotations

import ast
import inspect

import pytest

from trid3nt.assist.entry_help import help
from trid3nt.assist.search import mesh_corpus
from trid3nt.entry_rows import MESH_TEMPLATES
from trid3nt.mesh.meshers import get_mesher, op_names


def test_the_corpus_is_the_whole_roster():
    assert set(mesh_corpus()) == set(op_names(get_mesher("om2d")))


@pytest.mark.parametrize("op", sorted(mesh_corpus()))
def test_help_answers_for_the_op_by_bare_and_qualified_name(op):
    answer = help(op)
    assert answer == help(f"mesh_op:{op}")
    assert answer["kind"] == "mesh_op" and answer["name"] == op
    assert answer["phase"] in {"sizing", "lattice", "generation", "clean", "attach"}
    assert len(answer["description"]) > 80 and answer["summary"]
    assert answer["parameters"] and all(row["meaning"] for row in answer["parameters"].values())
    assert answer["references"]
    calls = [node.value for node in ast.walk(ast.parse(answer["example"])) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == "pipe"
             for node in [node.args[0]] if isinstance(node, ast.Constant)]
    assert op in calls


@pytest.mark.parametrize("op", sorted(mesh_corpus()))
def test_the_declared_parameters_are_the_real_signature(op):
    om = pytest.importorskip("oceanmesh")
    if not hasattr(om, op):
        pytest.skip("an om2d primitive, not a library function")
    real = inspect.signature(getattr(om, op)).parameters
    declared = mesh_corpus()[op]["parameters"]
    assert list(declared) == list(real)
    for name, parameter in real.items():
        assert declared[name]["required"] == (parameter.default is inspect.Parameter.empty)
        if parameter.default is not inspect.Parameter.empty and isinstance(parameter.default, (int, float, str, bool, type(None))):
            assert declared[name]["default"] == parameter.default


def test_an_unknown_mesh_op_is_a_typed_refusal():
    from trid3nt.errors import DeclarationError

    with pytest.raises(DeclarationError) as refused:
        help("mesh_op:feature_sizing_funtcion")
    assert refused.value.error_code == "ENTRY_HELP_NAME"


@pytest.mark.parametrize("name", sorted(MESH_TEMPLATES))
def test_help_answers_for_each_mesh_template(name):
    answer = help(name)
    assert answer == help(f"template:{name}")
    assert answer["mesh"] and answer["mesher"] and answer["description"]
    assert answer["operations"]
