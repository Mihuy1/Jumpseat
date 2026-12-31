"""Reject new Python suppressions relative to the PR base or the previous main tip."""

import argparse
import io
import re
import subprocess
import tokenize
import tomllib
from collections import Counter
from pathlib import Path

DIRECTIVE = re.compile(
    r"#\s*(?:(?:(?:ruff|flake8)\s*:\s*)?noqa\b|(?:type|pyright)\s*:\s*ignore\b)",
    re.IGNORECASE,
)


def suppressions(source: bytes):
    for token in tokenize.tokenize(io.BytesIO(source).readline):
        if token.type == tokenize.COMMENT and DIRECTIVE.search(token.string):
            yield token.start[0], token.line.strip()


def additions(before: bytes, after: bytes):
    remaining = Counter(line for _, line in suppressions(before))
    for number, line in suppressions(after):
        if remaining[line]:
            remaining[line] -= 1
        else:
            yield number, line


def ignores(source: bytes) -> set[tuple[str, str]]:
    lint = tomllib.loads(source.decode()).get("tool", {}).get("ruff", {}).get("lint", {})
    rules = {("*", rule) for rule in lint.get("ignore", [])}
    for key in ("per-file-ignores", "extend-per-file-ignores"):
        for pattern, codes in lint.get(key, {}).items():
            rules.update((pattern, code) for code in codes)
    return rules


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", default="HEAD")
    base = parser.parse_args().base
    if base == "0" * 40:  # first push to a new branch
        base = git("hash-object", "-t", "tree", "/dev/null").decode().strip()

    paths = ("*.py", "*.pyi", "pyproject.toml")
    changes = (
        git("diff", "--no-renames", "--diff-filter=AMT", "--name-status", "-z", base, "--", *paths)
        .decode()
        .split("\0")[:-1]
    )
    files = {path: status for status, path in zip(changes[::2], changes[1::2], strict=True)}
    for path in (
        git("ls-files", "--others", "--exclude-standard", "-z", "--", *paths).decode().split("\0")
    ):
        if path:
            files[path] = "A"

    failed = False
    for path, status in files.items():
        before = b"" if status == "A" else git("show", f"{base}:{path}")
        after = Path(path).read_bytes()
        if path == "pyproject.toml":
            for pattern, rule in sorted(ignores(after) - ignores(before)):
                print(f"{path}: new Ruff ignore for {pattern} ({rule})")
                failed = True
        else:
            for number, line in additions(before, after):
                print(f"{path}:{number}: new or changed suppression: {line}")
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
