import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_suppressions import blanket, comments, ignores

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_suppressions.py"


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa",
        "# NOQA: BLE001",
        "# reason  # noqa: S110",
        "# ruff: noqa: F401",
        "# ruff: ignore[F401]",
        "# ruff:file-ignore[F401]",
        "# ruff: disable[F401]",
        "# flake8: noqa",
        "# isort: skip",
        "# type: ignore[assignment]",
        "# ty: ignore",
        "# pyright: ignore[reportUnknownMemberType]",
        "# pragma: no cover",
    ],
)
def test_suppression(comment):
    source = f"x = 1  {comment}"
    assert list(comments(source.encode())) == [(1, source)]


def test_only_comments_count():
    assert not list(comments(b'example = "# noqa: BLE001"  # the type: ignore it\n'))


def test_suppressing_any_error():
    source = b"with suppress(OSError): pass\nwith suppress(Exception): pass\nwith contextlib.suppress(OSError, BaseException): pass"
    assert list(blanket(source)) == [2, 3]
    assert list(blanket(b"from contextlib import suppress as quiet\nwith quiet(builtins.Exception): pass")) == [2]


def test_settings_that_skip_checks():
    problems = ignores("pyproject.toml", b"""
[tool.ruff]
extend-exclude = ["evals"]
[tool.ruff.lint]
extend-select = ["S110"]
ignore = ["S110"]
per-file-ignores = {"tests/**" = ["TID251"]}
""")
    assert {"extend-exclude", "lint.ignore", "lint.per-file-ignores"} <= set(problems)
    assert {"extend", "lint.select"} <= set(ignores("ruff.toml", b'extend = "other.toml"\nlint.select = []'))
    assert "fix-only" in ignores("ruff.toml", b"fix-only = true")


def test_every_file_is_checked(tmp_path):
    def check():
        return subprocess.run([sys.executable, SCRIPT], cwd=tmp_path, check=False, capture_output=True, text=True)

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "pyproject.toml").write_bytes((SCRIPT.parents[1] / "pyproject.toml").read_bytes())
    old = tmp_path / "old.py"
    old.write_text("import sys  # noqa: F401\n")
    subprocess.run(["git", "add", "old.py"], cwd=tmp_path, check=True)
    (tmp_path / "new file.pyi").write_text("x: int  # type: ignore[assignment]\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub/ruff.toml").write_text('exclude = ["old.py"]\n')
    (tmp_path / "hidden.py").write_text("x = 1\n")
    (tmp_path / ".ignore").write_text("hidden.py\n")
    result = check()
    assert result.returncode == 1
    assert all(name in result.stdout for name in ("old.py:1:", "new file.pyi:1:", "sub/ruff.toml:",
                                               "hidden.py: skipped"))
    for path in (old, tmp_path / "new file.pyi", tmp_path / "sub/ruff.toml", tmp_path / ".ignore"):
        path.unlink()
    assert check().returncode == 0
    (tmp_path / "sub/ruff.toml").write_text("line-length = 80")
    assert "B904" in check().stdout
