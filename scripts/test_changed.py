"""Select the suite slices a change can affect, print why, and run them.

The paths changed since a ref (committed, staged, unstaged, plus untracked files under the product trees) are classified; a
product module selects every slice whose tests reach it through the import graph, read from the source. Foundations and test
infrastructure select every slice, a path no rule classifies selects every slice and is printed as unclassified, and
test-packages always runs. The slices run foreground through the Makefile's own targets, in the Makefile's order.

    venvs/agent/bin/python scripts/test_changed.py [--since REF] [--list]      (make test-changed [SINCE=REF])
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

PRODUCT_ROOTS = {"trid3nt": "trid3nt", "trid3nt_harness": "trid3nt_harness", "trid3nt_server": "trid3nt_server",
                 "contracts/trid3nt_contracts": "trid3nt_contracts"}
FOUNDATIONS = ("trid3nt/runtime/", "trid3nt/inputs/", "trid3nt/store/", "trid3nt/settings/", "contracts/")
INFRA_NAMES = {"conftest.py", "pyproject.toml", "Makefile", "pytest.ini", "setup.cfg", "tox.ini"}
INFRA_PREFIXES = ("tests/_fakes/", "tests/fixtures/")
PRODUCT_TREES = ("trid3nt/", "trid3nt_harness/", "trid3nt_server/", "plugin/", "workers/", "contracts/", "tests/", "scripts/")
IGNORED_PREFIXES = ("docs/local/", "dev/")
ALWAYS = "packages"
_DOTTED = re.compile(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)+$")


def slices(root: Path = REPO_ROOT) -> dict[str, list[str]]:
    """The Makefile's slices as ``{name: [test dirs]}``, in the Makefile's order."""
    found = {}
    for line in (root / "Makefile").read_text().splitlines():
        m = re.match(r"^test-([\w-]+):\s*;\s*\$\(PYTEST\)\s+(.*)$", line)
        if m:
            found[m.group(1)] = m.group(2).split()
    return found


def module_name(rel: str) -> str | None:
    """The dotted module a product source path defines, or ``None`` for a path outside the product packages."""
    for prefix, package in PRODUCT_ROOTS.items():
        if rel.startswith(prefix + "/") and rel.endswith(".py"):
            parts = [package, *rel[len(prefix) + 1:-3].split("/")]
            return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
    return None


class Graph:
    """The import graph of the product packages and the tests: static edges from import statements, dynamic edges from dotted
    string constants and f-string prefixes that name a module (the lazy registries load by such strings)."""

    def __init__(self, root: Path, extra_names: set[str] = frozenset()):
        self.root = root
        self.static: dict[str, set[str]] = {}
        self.dynamic: dict[str, set[str]] = {}
        self.tests: dict[str, tuple[set[str], set[str], str]] = {}
        self.test_text: dict[str, str] = {}
        sources: dict[str, tuple[str, str, bool]] = {}
        for prefix in PRODUCT_ROOTS:
            for path in sorted((root / prefix).rglob("*.py")):
                rel = path.relative_to(root).as_posix()
                if "__pycache__" not in rel and (name := module_name(rel)):
                    sources[name] = (rel, name if path.name == "__init__.py" else name.rpartition(".")[0], False)
        helpers = {}
        for path in sorted((root / "tests").rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in rel:
                continue
            if path.name.startswith("test_") or path.name == "conftest.py":
                sources[rel] = (rel, "", True)
            else:
                helpers[path.stem] = rel
                helpers["tests." + path.stem] = rel
        self.known = set(sources) | set(helpers) | set(extra_names)
        self.helpers = helpers
        for name, (rel, package, is_test) in sources.items():
            text = (root / rel).read_text(errors="replace")
            if is_test:
                self.test_text[rel] = text
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            static, dynamic = self._edges(tree, package)
            if is_test:
                self.tests[rel] = (static, dynamic, rel)
            else:
                self.static[name], self.dynamic[name] = static, dynamic
        self._memo: dict[tuple[str, bool], frozenset[str]] = {}

    def _edges(self, tree: ast.AST, package: str) -> tuple[set[str], set[str]]:
        static, dynamic = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                static.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    up = package.split(".")[:len(package.split(".")) - node.level + 1]
                    base = ".".join([*up, *([base] if base else [])])
                static.add(base)
                static.update(f"{base}.{a.name}" for a in node.names)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _DOTTED.match(node.value):
                dynamic.update(self._resolve(node.value))
            elif isinstance(node, ast.JoinedStr):
                dynamic.update(self._fstring(node, package))
        return static, dynamic

    def _resolve(self, dotted: str) -> list[str]:
        parts = dotted.split(".")
        for end in range(len(parts), 0, -1):
            if (name := ".".join(parts[:end])) in self.known:
                return [name]
        return []

    def _fstring(self, node: ast.JoinedStr, package: str) -> list[str]:
        values = node.values
        if values and isinstance(values[0], ast.Constant) and isinstance(values[0].value, str):
            prefix = values[0].value
        elif (len(values) > 1 and isinstance(values[0], ast.FormattedValue) and isinstance(values[0].value, ast.Name)
              and values[0].value.id in ("__name__", "__package__") and isinstance(values[1], ast.Constant)
              and str(values[1].value).startswith(".")):
            prefix = package + values[1].value
        else:
            return []
        prefix = prefix.rpartition(".")[0] + "." if "." in prefix else ""
        if not prefix or prefix.split(".")[0] not in PRODUCT_ROOTS.values():
            return []
        return [n for n in self.known if n.startswith(prefix) or n == prefix[:-1]]

    def closure(self, name: str, dynamic: bool = True) -> frozenset[str]:
        key = (name, dynamic)
        if key in self._memo:
            return self._memo[key]
        seen, stack = set(), [name]
        while stack:
            at = stack.pop()
            if at in seen:
                continue
            seen.add(at)
            parts = at.split(".")
            stack.extend(".".join(parts[:i]) for i in range(1, len(parts)))
            if at in self.helpers:
                continue
            stack.extend(self.static.get(at, ()))
            if dynamic:
                stack.extend(self.dynamic.get(at, ()))
        self._memo[key] = frozenset(seen)
        return self._memo[key]

    def test_closure(self, rel: str) -> frozenset[str]:
        """Everything a test file reaches: its own imports with the dynamic edges, plus what the conftests above it import
        statically (a conftest's autouse resets touch a registry without exercising what the registry could load)."""
        static, dynamic, _ = self.tests[rel]
        reached = set()
        for name in static | dynamic:
            reached |= self.closure(name)
        folder = Path(rel).parent
        while True:
            conftest = (folder / "conftest.py").as_posix()
            if conftest in self.tests:
                for name in self.tests[conftest][0] | self.tests[conftest][1]:
                    reached |= self.closure(name, dynamic=False)
            if folder == Path("tests"):
                return frozenset(reached)
            folder = folder.parent


def changed_paths(ref: str, root: Path = REPO_ROOT) -> tuple[list[str], set[str]]:
    """``(paths changed since ref, the subset that no longer exists)``; untracked files count under the product trees."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout

    paths, gone = [], set()
    for line in git("diff", "--name-status", "--no-renames", ref).splitlines():
        status, _, rel = line.partition("\t")
        paths.append(rel)
        if status == "D":
            gone.add(rel)
    for rel in git("ls-files", "--others", "--exclude-standard").splitlines():
        if rel.startswith(PRODUCT_TREES):
            paths.append(rel)
    return sorted(set(paths)), gone


def _mentions(graph: Graph, layout: dict[str, list[str]], needles: list[str]) -> set[str]:
    return {name for name, dirs in layout.items() for rel, text in graph.test_text.items()
            if rel.startswith(tuple(d.rstrip("/") + "/" for d in dirs)) and any(n in text for n in needles)}


def _reaching(graph: Graph, layout: dict[str, list[str]], match) -> set[str]:
    return {name for name, dirs in layout.items() for rel in graph.tests
            if rel.startswith(tuple(d.rstrip("/") + "/" for d in dirs)) and rel.endswith(".py")
            and not rel.endswith("conftest.py") and any(match(n) for n in graph.test_closure(rel))}


def select(paths: list[str], gone: set[str], layout: dict[str, list[str]], graph: Graph | None = None,
           root: Path = REPO_ROOT) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """``(slice -> reasons, unclassified paths, notes)`` for the changed paths."""
    if graph is None:
        graph = Graph(root, {n for rel in gone if (n := module_name(rel))})
    everything = set(layout)
    chosen: dict[str, list[str]] = {}
    unclassified, notes = [], []

    def add(names, reason):
        for name in names:
            chosen.setdefault(name, []).append(reason)

    for rel in paths:
        base = rel.rsplit("/", 1)[-1]
        if rel.startswith(IGNORED_PREFIXES):
            continue
        if base in INFRA_NAMES or rel.startswith(INFRA_PREFIXES) or (rel.startswith("tests/") and rel.count("/") == 1
                                                                     and base != "README.md"):
            add(everything, f"{rel}: test infrastructure")
        elif rel.startswith(FOUNDATIONS):
            add(everything, f"{rel}: foundation")
        elif rel.startswith("tests/"):
            owner = {n for n, dirs in layout.items() if any(rel.startswith(d.rstrip("/") + "/") for d in dirs)}
            if owner:
                add(owner, f"{rel}: its own slice")
            elif base != "README.md":
                unclassified.append(rel)
        elif rel.startswith("workers/"):
            add(_mentions(graph, layout, ["workers"]) or everything, f"{rel}: worker code")
            notes.append(f"{rel}: worker code is inert until its image is rebuilt and smoked through the image")
        elif rel.startswith("plugin/"):
            add({ALWAYS}, f"{rel}: the plugin")
            notes.append(f"{rel}: run scripts/install_plugin.sh; QGIS must restart to load it")
        elif (name := module_name(rel)) is not None:
            hit = _reaching(graph, layout, lambda n, name=name: n == name)
            add(hit or everything, f"{rel}: " + ("imported by the slice's tests" if hit else "reached by no test (fail safe)"))
        elif rel.startswith(("trid3nt/", "trid3nt_harness/", "trid3nt_server/")):
            package = rel.rsplit("/", 1)[0].replace("/", ".")
            needles = [base] + (["corpus"] if base == "corpus.yaml" else [])
            hit = _mentions(graph, layout, needles) | _reaching(graph, layout, lambda n, p=package: n == p or n.startswith(p + "."))
            add(hit or everything, f"{rel}: data read by the slice's tests" if hit else f"{rel}: read by no test (fail safe)")
        elif rel.startswith(("scripts/", "docs/")) or base == "README.md":
            add(_mentions(graph, layout, [base, rel]) or {ALWAYS}, f"{rel}: named by the slice's tests")
        else:
            unclassified.append(rel)
    if unclassified:
        add(everything, "unclassified path: " + ", ".join(unclassified))
    add({ALWAYS}, "always")
    return chosen, unclassified, notes


def main(argv: list[str]) -> int:
    since, only_list = "HEAD", False
    args = iter(argv)
    for arg in args:
        if arg == "--since":
            since = next(args)
        elif arg == "--list":
            only_list = True
        else:
            print(__doc__)
            return 2
    layout = slices()
    paths, gone = changed_paths(since)
    chosen, unclassified, notes = select(paths, gone, layout)
    print(f"changed since {since}: {len(paths)} paths")
    for name in layout:
        if name in chosen:
            print(f"  test-{name}: {len(chosen[name])} reason(s); first: {chosen[name][0]}")
    for rel in unclassified:
        print(f"  UNCLASSIFIED (selects every slice): {rel}")
    for note in notes:
        print(f"  NOTE: {note}")
    if only_list:
        return 0
    failed = []
    for name in layout:
        if name in chosen and subprocess.run(["make", f"test-{name}"], cwd=REPO_ROOT).returncode:
            failed.append(name)
    print("failed slices: " + ", ".join(failed) if failed else "selected slices green")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
