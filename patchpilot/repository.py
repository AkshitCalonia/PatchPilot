import ast
import difflib
import os
import re
import stat
from collections import Counter
from pathlib import Path, PurePosixPath

from .models import Proposal

PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\Z")
IGNORED = {"node_modules", "venv", "__pycache__", "build", "dist", "site-packages"}
TEXT = {".py", ".pyi", ".md", ".rst", ".toml", ".ini", ".cfg", ".txt", ".json", ".csv", ".yaml", ".yml"}
SUPPRESSION = re.compile(r"#\s*(?:noqa|ruff:\s*noqa|type:\s*ignore|mypy:|pragma:\s*no cover)\b[^\r\n]*", re.I)


def valid_path(name: str) -> bool:
    return bool(PATH.fullmatch(name)) and not any(
        part in {".", ".."} for part in PurePosixPath(name).parts
    )


def snapshot(root: Path, repository: str) -> dict[str, str]:
    root = root.resolve()
    repo = (root / repository).resolve()
    if not repo.is_relative_to(root) or not repo.is_dir():
        raise ValueError("repository must be inside the configured repository root")
    result = {}
    total = 0
    visited = 0
    for folder, dirs, files in os.walk(repo, followlinks=False):
        visited += 1
        if visited > 3000:
            raise ValueError("repository exceeds the scan limit")
        base = Path(folder)
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d not in IGNORED and not linked(base / d)
        )
        for name in sorted(files):
            visited += 1
            if visited > 3000:
                raise ValueError("repository exceeds the scan limit")
            path = base / name
            if linked(path) or not path.is_file() or path.suffix not in TEXT:
                continue
            if name.startswith(".") and name != ".patchpilot.json":
                continue
            key = path.relative_to(repo).as_posix()
            if not valid_path(key):
                raise ValueError(f"unsupported file path: {key}")
            with path.open("rb") as file:
                data = file.read(128_001)
            total += len(data)
            if len(data) > 128_000 or total > 2_000_000 or len(result) >= 300:
                raise ValueError("repository exceeds the file or byte limit")
            try:
                result[key] = data.decode("utf-8").replace("\r\n", "\n")
            except UnicodeError as error:
                raise ValueError(f"expected UTF-8 text: {key}") from error
            if "\0" in result[key]:
                raise ValueError(f"expected text: {key}")
    if not any(editable(key) for key in result):
        raise ValueError("repository needs an editable Python source file")
    return result


def linked(path: Path) -> bool:
    attributes = getattr(path.lstat(), "st_file_attributes", 0)
    return path.is_symlink() or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def editable(name: str) -> bool:
    path = PurePosixPath(name.lower())
    return (
        valid_path(name) and path.suffix == ".py"
        and not any(part.startswith(".") or part in {"test", "tests", "benchmarks", "checks", "ci"} for part in path.parts)
        and path.name not in {"conftest.py", "setup.py", "sitecustomize.py", "usercustomize.py", "noxfile.py"}
        and not path.name.startswith(("test_", "check_"))
        and not path.name.endswith(("_test.py", "_check.py"))
    )


def materialize(source: dict[str, str], target: Path) -> None:
    target.mkdir(mode=0o755)
    for name, body in source.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
        path.chmod(0o644)


def apply(source: dict[str, str], proposal: Proposal, protected=()) -> tuple[dict[str, str], str]:
    candidate = source.copy()
    for edit in proposal.edits:
        if not editable(edit.path) or edit.path not in candidate or edit.path in protected:
            raise ValueError(f"protected or missing file: {edit.path}")
        if "\0" in edit.after or candidate[edit.path].count(edit.before) != 1:
            raise ValueError(f"edit must match exactly once: {edit.path}")
        candidate[edit.path] = candidate[edit.path].replace(edit.before, edit.after, 1)
        if not candidate[edit.path].strip():
            raise ValueError(f"edit would empty {edit.path}")
    for name, body in candidate.items():
        if body != source[name]:
            validate_python_change(name, source[name], body)
    diff = "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for name in sorted(source) if source[name] != candidate[name]
        for line in difflib.unified_diff(
            source[name].splitlines(keepends=True), candidate[name].splitlines(keepends=True),
            fromfile=f"a/{name}", tofile=f"b/{name}",
        )
    )
    if not diff:
        raise ValueError("proposal contains no change")
    return candidate, diff


def validate_python_change(name, before, after):
    if Counter(SUPPRESSION.findall(after)) - Counter(SUPPRESSION.findall(before)):
        raise ValueError(f"proposal adds check suppression: {name}")
    try:
        new_tree = ast.parse(after, filename=name)
    except (SyntaxError, ValueError, RecursionError) as error:
        raise ValueError(f"proposal contains invalid Python: {name}") from error
    try:
        old_tree = ast.parse(before, filename=name)
    except (SyntaxError, ValueError, RecursionError):
        old_tree = ast.Module(body=[], type_ignores=[])
    old_controls = verification_controls(old_tree)
    new_controls = verification_controls(new_tree)
    if not new_controls <= old_controls:
        raise ValueError(f"proposal changes test or check controls: {name}")


def verification_controls(tree):
    tools = {"pytest", "unittest", "_pytest", "ruff", "mypy", "coverage"}
    return {
        ast.dump(node) for node in ast.walk(tree)
        if (isinstance(node, ast.Import) and any(alias.name.split(".")[0] in tools for alias in node.names))
        or (isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in tools)
        or (isinstance(node, ast.Name) and node.id.startswith(("pytest_", "PYTEST_")))
        or (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in tools)
    }
