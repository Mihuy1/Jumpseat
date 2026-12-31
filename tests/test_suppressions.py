import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_suppressions import additions, ignores

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_suppressions.py"


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa",
        "# NOQA: BLE001",
        "# reason  # noqa: S110",
        "# ruff: noqa: F401",
        "# flake8: noqa",
        "# type: ignore[assignment]",
        "# pyright: ignore[reportUnknownMemberType]",
    ],
)
def test_new_suppression(comment):
    source = f"x = 1  {comment}"
    assert list(additions(b"", source.encode())) == [(1, source)]


def test_existing_suppression_cannot_cover_a_second_line_or_change_rules():
    line = b"except Exception:  # noqa: BLE001\n"
    assert not list(additions(line, b"\n" + line))
    assert list(additions(line, line * 2)) == [(2, line.decode().strip())]
    assert list(additions(line, line.rstrip() + b", S110"))
    assert not list(additions(line, b""))
    assert not list(additions(b"", b'example = "# noqa: BLE001"\n'))


def test_config_ignores():
    assert ignores(b"""
[tool.ruff.lint]
ignore = ["S110"]
per-file-ignores = {"tests/**" = ["TID251"]}
extend-per-file-ignores = {"app.py" = ["BLE001"]}
""") == {("*", "S110"), ("tests/**", "TID251"), ("app.py", "BLE001")}


def test_check_against_git_base(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)

    def check():
        return subprocess.run(
            [sys.executable, SCRIPT, "HEAD"],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
        )

    git("init", "-q")
    module = tmp_path / "module.py"
    module.write_text("import sys  # noqa: F401\n")
    git("add", "module.py")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base")
    module.write_text("\nimport sys  # noqa: F401\n")
    assert check().returncode == 0
    module.write_text("import os  # noqa: F401\n")
    git("add", "module.py")
    (tmp_path / "new file.pyi").write_text("x: int  # type: ignore[assignment]\n")
    result = check()
    assert result.returncode == 1
    assert "module.py:1:" in result.stdout
    assert "new file.pyi:1:" in result.stdout
