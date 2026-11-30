"""``make test-changed`` selects the slices a change can reach, from the import graph and the path rules, and fails safe."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "test_changed.py"
spec = importlib.util.spec_from_file_location("test_changed", SCRIPT)
tc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tc)

LAYOUT = {"alpha": ["tests/alpha"], "beta": ["tests/beta"], "packages": ["tests/contracts", "tests/plugin"]}


def _write(root, rel, text=""):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def tree(tmp_path):
    """A small repo: alpha's test imports trid3nt.a (which imports trid3nt.deep), beta's names trid3nt.b by string."""
    for rel in ("trid3nt/__init__.py", "trid3nt/deep.py", "trid3nt/c.py", "trid3nt/lazy/__init__.py", "trid3nt/lazy/one.py",
                "trid3nt/unused.py", "tests/contracts/test_k.py"):
        _write(tmp_path, rel)
    _write(tmp_path, "trid3nt/a.py", "from trid3nt import deep\n")
    _write(tmp_path, "trid3nt/b.py", "x = 1\n")
    _write(tmp_path, "trid3nt/loader.py", 'import importlib\nimportlib.import_module(f"trid3nt.lazy.{name}")\n')
    _write(tmp_path, "trid3nt/data/rows.yaml", "k: v\n")
    _write(tmp_path, "trid3nt/data/__init__.py", "")
    _write(tmp_path, "tests/alpha/test_a.py", "import trid3nt.a\nimport trid3nt.gone\n")
    _write(tmp_path, "tests/beta/test_b.py", 'MOD = "trid3nt.b"\nimport trid3nt.loader\n"corpus"\nopen("rows.yaml")\n')
    _write(tmp_path, "docs/design/x.md", "x\n")
    _write(tmp_path, "tests/beta/test_docs.py", 'open("docs/design/x.md")\n')
    return tmp_path


def _pick(tree, paths, gone=()):
    chosen, unclassified, notes = tc.select(paths, set(gone), LAYOUT, root=tree)
    return set(chosen), unclassified, notes


def test_a_module_selects_the_slices_whose_tests_import_it_directly_or_transitively(tree):
    assert _pick(tree, ["trid3nt/a.py"])[0] == {"alpha", "packages"}
    assert _pick(tree, ["trid3nt/deep.py"])[0] == {"alpha", "packages"}


def test_a_module_named_by_a_string_selects_the_slice_that_names_it(tree):
    assert _pick(tree, ["trid3nt/b.py"])[0] == {"beta", "packages"}


def test_a_module_a_loader_imports_by_prefix_is_reached_through_the_loader(tree):
    assert _pick(tree, ["trid3nt/lazy/one.py"])[0] == {"beta", "packages"}


def test_a_deleted_module_selects_the_slice_that_imported_its_old_path(tree):
    assert _pick(tree, ["trid3nt/gone.py"], gone=["trid3nt/gone.py"])[0] == {"alpha", "packages"}


def test_a_module_no_test_reaches_selects_every_slice(tree):
    assert _pick(tree, ["trid3nt/unused.py"])[0] == set(LAYOUT)


@pytest.mark.parametrize("rel", ["trid3nt/runtime/x.py", "trid3nt/inputs/x.py", "trid3nt/store/x.py", "trid3nt/settings/x.py",
                                 "contracts/trid3nt_contracts/x.py"])
def test_a_foundation_selects_every_slice(tree, rel):
    assert _pick(tree, [rel])[0] == set(LAYOUT)


@pytest.mark.parametrize("rel", ["tests/conftest.py", "tests/alpha/conftest.py", "tests/_fakes/ws.py", "tests/seated.py",
                                 "tests/fixtures/a.json", "pyproject.toml", "Makefile", "pytest.ini"])
def test_test_infrastructure_selects_every_slice(tree, rel):
    assert _pick(tree, [rel])[0] == set(LAYOUT)


def test_a_test_file_selects_its_own_slice(tree):
    assert _pick(tree, ["tests/alpha/test_a.py"])[0] == {"alpha", "packages"}


def test_a_data_file_selects_the_slices_whose_tests_name_it(tree):
    assert _pick(tree, ["trid3nt/data/rows.yaml"])[0] == {"beta", "packages"}
    assert _pick(tree, ["trid3nt/data/corpus.yaml"])[0] == {"beta", "packages"}


def test_a_doc_selects_the_slices_that_name_it_and_otherwise_only_packages(tree):
    assert _pick(tree, ["docs/design/x.md"])[0] == {"beta", "packages"}
    assert _pick(tree, ["docs/design/other.md"])[0] == {"packages"}


def test_worker_code_selects_the_worker_tests_and_prints_the_image_rebuild(tree):
    _write(tree, "tests/alpha/test_w.py", 'open("workers/x/entrypoint.py")\n')
    picked, _, notes = _pick(tree, ["workers/x/entrypoint.py"])
    assert picked == {"alpha", "packages"} and "rebuilt" in notes[0]


def test_the_plugin_selects_packages_and_prints_the_install(tree):
    picked, _, notes = _pick(tree, ["plugin/plugin.py"])
    assert picked == {"packages"} and "install_plugin" in notes[0]


def test_a_path_no_rule_classifies_selects_every_slice_and_is_reported(tree):
    picked, unclassified, _ = _pick(tree, ["mystery.bin"])
    assert picked == set(LAYOUT) and unclassified == ["mystery.bin"]


def test_packages_always_runs(tree):
    assert "packages" in _pick(tree, [])[0]


def test_the_slices_are_the_makefiles(tree):
    layout = tc.slices(SCRIPT.parents[1])
    assert layout["packages"] == ["tests/contracts", "tests/plugin"] and list(layout)[0] == "fetchers"


def test_changed_paths_reads_commits_working_tree_and_untracked_product_files(tmp_path):
    def git(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True,
                       capture_output=True)

    git("init", "-q")
    _write(tmp_path, "trid3nt/a.py", "1\n")
    _write(tmp_path, "trid3nt/old.py", "1\n")
    git("add", "."); git("commit", "-qm", "base")
    _write(tmp_path, "trid3nt/a.py", "2\n")
    (tmp_path / "trid3nt/old.py").unlink()
    _write(tmp_path, "trid3nt/new.py", "1\n")
    _write(tmp_path, "stray.db", "x")
    paths, gone = tc.changed_paths("HEAD", tmp_path)
    assert paths == ["trid3nt/a.py", "trid3nt/new.py", "trid3nt/old.py"] and gone == {"trid3nt/old.py"}
