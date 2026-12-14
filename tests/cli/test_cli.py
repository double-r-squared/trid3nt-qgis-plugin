"""The command line delegates to the SDK against an isolated case root."""

import json
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from trid3nt.cli import main
from trid3nt.workspace import cases
from trid3nt.workspace.runs import Runs


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("TRID3NT_HOME", str(tmp_path))
    cases._FOUND.clear()


def call(capsys, *args):
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_cases_and_models(capsys):
    code, out, _ = call(capsys, "cases", "new", "First")
    assert code == 0
    assert json.loads(out)["title"] == "First"
    assert json.loads(call(capsys, "cases")[1])[0]["title"] == "First"
    assert json.loads(call(capsys, "cases", "show", "First")[1])["models"] == {}
    assert json.loads(call(capsys, "models", "First")[1]) == {}
    assert json.loads(call(capsys, "runs", "First")[1]) == []
    path = cases.find_case("First")
    assert json.loads(call(capsys, "cases", "rename", str(path), "Second")[1])["title"] == "Second"
    assert call(capsys, "cases", "rm", "Second")[0] == 0
    assert cases.find_case("Second") is None
    assert call(capsys, "cases", "show", "missing")[0] == 1
    assert cases.find_case("missing") is None


def test_export_light(capsys, monkeypatch, tmp_path):
    cases.create_case("First")
    monkeypatch.chdir(tmp_path)
    export = cases.export_case
    calls = []

    def capture(where, *, data):
        calls.append(data)
        return export(where, data=data)

    monkeypatch.setattr(cases, "export_case", capture)
    code, out, _ = call(capsys, "cases", "export", "First", "--light")
    assert code == 0
    assert Path(out.strip()).is_file()
    assert calls == [False]


def test_logs_and_cancel(capsys, monkeypatch):
    cases.create_case("First")
    seen = []
    monkeypatch.setattr(Runs, "log", lambda self, run_id, level: [SimpleNamespace(kind="note", args=[f"{run_id}:{level}"])])
    monkeypatch.setattr(Runs, "cancel", lambda self, run_id, force: seen.append((self.root, run_id, force)) or "stopped")
    assert call(capsys, "logs", "First", "r1", "-v", "0")[1].strip() == "r1:0"
    assert json.loads(call(capsys, "cancel", "First", "r1", "--force")[1]) == "stopped"
    assert seen == [(cases.find_case("First"), "r1", True)]
    with pytest.raises(SystemExit):
        main(["logs", "First", "r1", "-v", "3"])


def test_settings(capsys):
    assert any(row["name"] == "VERBOSE" for row in json.loads(call(capsys, "settings")[1]))
    assert call(capsys, "settings", "VERBOSE", "2")[0] == 0
    assert json.loads(call(capsys, "settings", "VERBOSE")[1])[0]["value"] == 2
    assert call(capsys, "settings", "VERBOSE", "null")[0] == 0
    assert call(capsys, "settings", "NO_SUCH_SETTING")[0] == 1


def test_entry_point():
    project = Path(__file__).resolve().parents[2] / "pyproject.toml"
    entry = tomllib.loads(project.read_text())["project"]["scripts"]["trid3nt"]
    assert entry == "trid3nt.cli:main"
    from importlib import import_module
    module, name = entry.split(":")
    assert getattr(import_module(module), name) is main
