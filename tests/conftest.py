"""No test sees the user's own settings or Keychain."""
import json
import sys
from types import SimpleNamespace

import pytest

from openskydive import settings
from openskydive.model import key

# Stands in for macOS's `security`. Notes how it was called, and keeps the keys in a file.
SECURITY = """#!{python}
import json, pathlib, shlex, sys

calls, items = pathlib.Path({calls!r}), pathlib.Path({items!r})
text = sys.stdin.read()
with calls.open("a") as f:
    f.write(json.dumps([sys.argv[1:], text]) + "\\n")
stored = json.loads(items.read_text())
words = shlex.split(text) if sys.argv[1:] == ["-i"] else sys.argv[1:]
option = dict(zip(words, words[1:]))
place = option["-s"] + " " + option["-a"]
if words[0] == "add-generic-password":
    if place in stored and "-U" not in words:
        sys.exit(45)
    items.write_text(json.dumps({{**stored, place: option["-w"]}}))
elif words[0] == "delete-generic-password":
    if place not in stored:
        sys.exit(44)
    stored.pop(place)
    items.write_text(json.dumps(stored))
elif place in stored:
    print(stored[place])
else:
    sys.exit(44)
"""


@pytest.fixture(scope="session", autouse=True)
def not_the_users_own(tmp_path_factory):
    """For the whole run, so that nothing is left open between two tests either."""
    folder = tmp_path_factory.mktemp("home")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "DEFAULT", folder / "config.toml")
        patch.setattr(key, "SECURITY", str(folder / "no-security-in-tests"))
        patch.setenv("OPENSKYDIVE_CONFIG", str(folder / "config.toml"))
        patch.setenv("OPENSKYDIVE_RUNS", str(folder / "runs"))
        yield


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    """Where the settings are in this test. The file isn't there yet."""
    file = tmp_path / "settings" / "config.toml"
    monkeypatch.setenv("OPENSKYDIVE_CONFIG", str(file))
    return file


@pytest.fixture
def keychain(tmp_path, monkeypatch):
    calls, items = tmp_path / "security-calls", tmp_path / "security-items"
    calls.write_text("")
    items.write_text("{}")
    program = tmp_path / "security"
    program.write_text(SECURITY.format(python=sys.executable, calls=str(calls), items=str(items)))
    program.chmod(0o755)
    monkeypatch.setattr(key, "SECURITY", str(program))
    return SimpleNamespace(
        calls=lambda: [json.loads(line) for line in calls.read_text().splitlines()],
        items=lambda: json.loads(items.read_text()),
    )
