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
IGNORES = (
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
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and "suppress" in (getattr(node.func, "id", ""), getattr(node.func, "attr", ""))
                and any(getattr(arg, "id", "") in ("Exception", "BaseException") for arg in node.args)):
            yield node.lineno


def ignores(name: str, source: bytes) -> list[str]:
    """The settings that make Ruff skip a rule or a file. Ruff also reads them outside of `lint`."""
    ruff = tomllib.loads(source.decode())
    if name == "pyproject.toml":
        ruff = ruff.get("tool", {}).get("ruff", {})
    return [prefix + key for prefix, table in (("", ruff), ("lint.", ruff.get("lint", {})))
            for key in IGNORES if key in table]


def linted() -> set[Path]:
    shown = subprocess.check_output([sys.executable, "-m", "ruff", "check", "--show-files", "."], text=True)
    return {Path(line).resolve() for line in shown.splitlines()}


def main() -> int:
    listed = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"])
    checked = linted()
    failed = False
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
