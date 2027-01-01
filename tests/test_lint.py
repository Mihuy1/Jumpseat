"""Enforce Ruff lint rules, and that raw Qt controls stay out of the app, as part of pytest."""
from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

from jumpseat.agent.gate import read_only
from jumpseat.desktop.base import Desktop

ROOT = Path(__file__).resolve().parent.parent


def test_ruff_check_passes() -> None:
    ruff = shutil.which("ruff", path=str(Path(sys.executable).parent)) or shutil.which("ruff")
    assert ruff is not None, "ruff must be installed in the dev environment"
    result = subprocess.run(
        [ruff, "check", "."],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"ruff check failed:\n{result.stdout}{result.stderr}"


def test_only_styled_combo_box_uses_the_raw_one() -> None:
    package = ROOT / "src/jumpseat"
    users = {
        path.relative_to(package).as_posix()
        for path in package.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if "QComboBox" in (getattr(node, "id", ""), getattr(node, "attr", ""), getattr(node, "name", ""))
    }
    assert users == {"ui/cloud_form.py"}, "use StyledComboBox from jumpseat.ui.cloud_form"


def test_only_the_gate_sends_input() -> None:
    inputs = {name for name in vars(Desktop) if not name.startswith("_")}
    assert {"click", "key", "move", "open"} <= inputs
    view = read_only(Mock())
    assert view.observe and not [name for name in inputs if hasattr(view, name)]

    agent = ROOT / "src/jumpseat/agent"
    around = []
    for path in agent.rglob("*.py"):
        if path == agent / "gate.py":
            continue
        nodes = list(ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
        called = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
        for node in nodes:
            if not isinstance(node, ast.Attribute) or node.attr not in inputs:
                continue
            owner = ast.unparse(node.value)
            # Also a method that is only passed on or given a name. An element has a `key` of its own.
            data = node.attr == "key" and id(node) not in called and "desktop" not in owner
            if not data and owner not in ("gate", "self._gate", "os", "file", "self._file", "self._trace"):
                around.append(f"{path.relative_to(agent)}:{node.lineno} {ast.unparse(node)}")
    assert not around, "send input through jumpseat.agent.gate.Gate"
