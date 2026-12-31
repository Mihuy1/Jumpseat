"""Reject every comment and setting that turns a check off."""

import ast
import io
import re
import subprocess
import sys
import tokenize
import tomllib
from collections.abc import Iterator
from pathlib import Path

DIRECTIVE = re.compile(
    r"""\#\s*(?:
        (?:(?:ruff|flake8)\s*:\s*)?noqa\b
        | ruff\s*:\s*(?:ignore|file-ignore|disable)\b
        | (?:ruff\s*:\s*)?isort\s*:\s*(?:skip|skip_file|off)\b
        | (?:type|ty|pyright|pyrefly|mypy)\s*:\s*ignore\b
        | pyright\s*:\s*(?:basic\b|report\w+\s*=)
        | mypy\s*:\s*(?:disable-error-code|allow-)
        | pylint\s*:\s*(?:disable|skip-file)\b
        | pragma\s*:\s*no\s+cover\b
        | nosec\b
    )""",
    re.IGNORECASE | re.VERBOSE,
)
RUFF_FILES = ("pyproject.toml", "ruff.toml", ".ruff.toml")
REQUIRED = {"BLE001", "S110", "S112", "B904", "PGH003", "PGH004", "RUF100"}
IGNORES = (
    "fix", "fix-only",  # CI must report findings even if Ruff could fix them
    "ignore", "extend-ignore", "per-file-ignores", "extend-per-file-ignores", "exclude", "extend-exclude", "include",
    "select",  # replaces Ruff's own set of rules; `extend-select` adds to it
    "extend",  # takes settings from a file that isn't looked at here
)


def comments(source: bytes) -> Iterator[tuple[int, str]]:
    for token in tokenize.tokenize(io.BytesIO(source).readline):
        if token.type == tokenize.COMMENT and DIRECTIVE.search(token.string):
            yield token.start[0], token.line.strip()


def blanket(source: bytes) -> Iterator[int]:
    """Where `suppress(Exception)` hides any error, which Ruff doesn't notice."""
    tree = ast.parse(source)
    names = {"suppress"}
    errors = {"Exception", "BaseException"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for item in node.names:
                if node.module == "contextlib" and item.name == "suppress" and item.asname:
                    names.add(item.asname)
                if node.module == "builtins" and item.name in errors and item.asname:
                    errors.add(item.asname)

    def name(node: ast.expr) -> str:
        return getattr(node, "id", "") or getattr(node, "attr", "")

    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and name(node.func) in names
                and any(name(arg) in errors for arg in node.args)):
            yield node.lineno


def ignores(name: str, source: bytes) -> list[str]:
    """The settings that make Ruff skip a rule or a file. Ruff also reads them outside of `lint`."""
    ruff = tomllib.loads(source.decode())
    if name == "pyproject.toml":
        ruff = ruff.get("tool", {}).get("ruff")
        if ruff is None:
            return []
    lint = ruff.get("lint", {})
    problems = [prefix + key for prefix, table in (("", ruff), ("lint.", lint))
                for key in IGNORES if key in table]
    # The nearest configuration replaces its parent's rules, even if it only sets line-length.
    missing = REQUIRED.difference(lint.get("extend-select", []))
    if missing:
        problems.append("missing from lint.extend-select: " + ", ".join(sorted(missing)))
    return problems


def linted() -> set[Path]:
    shown = subprocess.check_output([sys.executable, "-m", "ruff", "check", "--show-files", "."], text=True)
    return {Path(line).resolve() for line in shown.splitlines()}


def main() -> int:
    listed = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"])
    checked = linted()
    root = Path("pyproject.toml")
    failed = not root.is_file() or "ruff" not in tomllib.loads(root.read_text()).get("tool", {})
    if failed:
        print("pyproject.toml: missing [tool.ruff]")
    for path in map(Path, filter(None, listed.decode().split("\0"))):
        if not path.is_file():  # deleted, but not yet in Git
            continue
        if path.suffix in (".py", ".pyi"):
            if path.resolve() not in checked:
                print(f"{path}: skipped by Ruff")
                failed = True
            for number in blanket(path.read_bytes()):
                print(f"{path}:{number}: suppress() of any error: name the expected ones, or catch and log it")
                failed = True
            for number, line in comments(path.read_bytes()):
                print(f"{path}:{number}: suppression: {line}")
                failed = True
        elif path.name in RUFF_FILES:
            for key in ignores(path.name, path.read_bytes()):
                print(f"{path}: Ruff setting that skips checks: {key}")
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
