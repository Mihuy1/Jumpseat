"""The user's settings: ~/.config/openskydive/config.toml, or the file OPENSKYDIVE_CONFIG names.

A mistake in the file is an error with its line, never skipped."""
from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .never import Never, plain_app, site_host, words

DEFAULT = Path.home() / ".config/openskydive/config.toml"

TEMPLATE = """\
# Settings of OpenSkydive. They are read when it starts.

use = "cloud"      # "cloud": a service on the internet. "local": a model on this Mac.

# The cloud model. Your request and the text of the window in front are sent to this address,
# and sometimes a picture of that window. Any service with an OpenAI-style interface can be used.
# Other services work too (change address, model and thinking, then run: openskydive key;
# pick a model with vision support if you want screenshot clicking to work):
#   OpenAI:     https://api.openai.com/v1     (API key, or auth = "chatgpt" with: openskydive login)
#   OpenRouter: https://openrouter.ai/api/v1  (key, or sign in with: openskydive login openrouter)
#   Cerebras:   https://api.cerebras.ai/v1    (e.g. thinking = "low" or "")
# Keys and sign-in tokens are not kept here. Store a key with: openskydive key
[cloud]
address = "https://generativelanguage.googleapis.com/v1beta/openai"
model = "gemini-3.5-flash-lite"
thinking = "minimal"      # none, minimal, low, medium, high or xhigh; "" for services without it
tier = ""                 # "priority": Google may answer faster when it is busy. Free on the free plan,
                          # else about 1.8 times the price.
# auth = "key"            # "key" (default) or "chatgpt" (Sign in with ChatGPT on https://api.openai.com/v1)

# Apps and websites OpenSkydive must stay out of, such as your bank. It doesn't open them, click or
# type in them, and what they show is not sent to the model. Take away the # in front of a line to
# use it, and put your own between the quotes, with a comma between two.
# Password managers, Terminal and permission prompts are always blocked, also when they aren't here.
[never]
# The whole name, as in the Dock, or the app's id.
# apps = ["Discord", "com.apple.MobileSMS"]
# "mybank.example" also covers www.mybank.example, login.mybank.example and every page on them.
# Tabs with "mybank" in their name are hidden from the model too.
# sites = ["mybank.example"]
# More words that hide a tab, for sites whose tabs are called something else. They only hide tabs:
# what blocks the page itself is its address above.
# tab_words = ["Netbank"]
"""

ADDRESS = re.compile(r"(https?)://([a-z0-9.-]+|\[[0-9a-f:]+\])(?::(\d{1,5}))?(/[\w.~/%@:+-]*)?",
                     re.IGNORECASE | re.ASCII)
LOOPBACK = re.compile(r"localhost|127\.\d+\.\d+\.\d+|\[::1\]", re.IGNORECASE | re.ASCII)
THINKING = ("", "none", "minimal", "low", "medium", "high", "xhigh")
AUTH = ("", "key", "chatgpt")
OPENAI_ADDRESS = "https://api.openai.com/v1"


class SettingsError(Exception):
    """Something is wrong with the settings file. The message is for the user."""


@dataclass(frozen=True, slots=True)
class Cloud:
    address: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    model: str = "gemini-3.5-flash-lite"
    thinking: str = "minimal"
    tier: str = ""
    auth: str = ""

    @property
    def host(self) -> str:
        """With the port, if there is one. The key is stored for this and sent nowhere else."""
        _, host, port, _ = ADDRESS.fullmatch(self.address).groups()
        return host.lower() + (f":{port}" if port else "")


@dataclass(frozen=True, slots=True)
class Settings:
    use: str = "cloud"
    cloud: Cloud = field(default_factory=Cloud)
    never: Never = field(default_factory=Never)


def _use(value: Any) -> str:
    return "" if value in ("cloud", "local") else 'must be "cloud" or "local"'


def _address(value: Any) -> str:
    found = ADDRESS.fullmatch(value) if isinstance(value, str) else None
    if not found or not 0 < int(found[3] or 443) < 65536:
        return 'must be a web address in quotes, such as "https://example.com/v1"'
    if found[1].lower() == "http" and not LOOPBACK.fullmatch(found[2]):
        return "must start with https://, or anyone on the way could read what is sent"
    return ""


def _model(value: Any) -> str:
    good = isinstance(value, str) and re.fullmatch(r"[!-~]+", value)
    return "" if good else "must be the name of a model in quotes, without spaces"


def _thinking(value: Any) -> str:
    return "" if value in THINKING else f'must be one of "{'", "'.join(THINKING[1:])}", or ""'


def _tier(value: Any) -> str:
    good = isinstance(value, str) and re.fullmatch(r"[a-z_]*", value)
    return "" if good else 'must be a word in quotes such as "priority", or ""'


def _auth(value: Any) -> str:
    return "" if value in AUTH else 'must be "key", "chatgpt", or ""'


def _texts(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _apps(value: Any) -> str:
    if not _texts(value):
        return 'must be a list of names in quotes, such as ["Discord"]'
    for name in value:
        if not plain_app(name):
            return "has an empty name in it"
        if "/" in name:
            return f"has {name!r} in it. Write only the name of the app, as in the Dock"
    return ""


def _sites(value: Any) -> str:
    if not _texts(value):
        return 'must be a list of websites in quotes, such as ["mybank.example"]'
    for site in value:
        host = site_host(site)
        if "." not in host and host != "localhost":
            return f'has {site!r} in it, which is not a website such as "mybank.example"'
    return ""


def _tab_words(value: Any) -> str:
    if not _texts(value):
        return 'must be a list of words in quotes, such as ["Netbank"]'
    for word in value:
        if not words(word):
            return f"has {word!r} in it, which has no letters or digits"
    return ""


# What may be in the file. Each check returns what is wrong with a value, or "".
Checks = dict[str, Callable[[Any], str]]
TOP: Checks = {"use": _use}
SECTIONS: dict[str, Checks] = {
    "cloud": {"address": _address, "model": _model, "thinking": _thinking, "tier": _tier,
              "auth": _auth},
    "never": {"apps": _apps, "sites": _sites, "tab_words": _tab_words},
}


def path() -> Path:
    return Path(os.environ.get("OPENSKYDIVE_CONFIG") or DEFAULT)


def load() -> Settings:
    """Makes the file, with explanations in it, when there is none."""
    file = path()
    try:
        if not os.path.lexists(file):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(TEMPLATE, encoding="utf-8")
        text = file.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        line = error.object[:error.start].count(b"\n") + 1
        raise _mistake(line, "this is not plain text (UTF-8)") from None
    except OSError as error:
        raise SettingsError(f"Could not use the settings in {_shown(file)}: {error.strerror}.") from error
    return parse(text)


def parse(text: str) -> Settings:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        reason = re.sub(r" \(at .*\)$", "", str(error))
        raise _mistake(_line(text), f"this can’t be read ({reason}). Write settings as "
                                    'name = "value", with the quotes') from None
    for name, value in data.items():
        if name in TOP:
            if wrong := TOP[name](value):
                raise _mistake(_line(text, name), f"{name} {wrong}")
        elif name not in SECTIONS:
            kind = "section" if isinstance(value, dict) else "setting"
            known = ", ".join([*TOP, *(f"[{s}]" for s in SECTIONS)])
            raise _mistake(_line(text, name), f"there is no {kind} {name!r}, only {known}")
        elif not isinstance(value, dict):
            raise _mistake(_line(text, name), f"{name} must be a section: [{name}]")
        else:
            _check_section(text, name, value)
    cloud_data = data.get("cloud", {})
    cloud = Cloud(**cloud_data)
    if cloud.auth == "chatgpt" and not _is_openai_address(cloud.address):
        where = "address" if "address" in cloud_data else "auth"
        raise _mistake(_line(text, "cloud", where),
                       f'auth = "chatgpt" only works with address = "{OPENAI_ADDRESS}"')
    never = {name: tuple(v.strip() for v in values) for name, values in data.get("never", {}).items()}
    return Settings(data.get("use", "cloud"), cloud, Never(**never, file=_shown(path())))


def _is_openai_address(address: str) -> bool:
    found = ADDRESS.fullmatch(address)
    if not found:
        return False
    scheme, host, port, tail = found.groups()
    return (scheme.lower() == "https" and host.lower() == "api.openai.com" and not port
            and (tail or "").rstrip("/") == "/v1")


def _check_section(text: str, section: str, values: dict[str, Any]) -> None:
    checks = SECTIONS[section]
    for name, value in values.items():
        if name not in checks:
            wrong = f"there is no setting {name!r} in [{section}], only {', '.join(checks)}"
            raise _mistake(_line(text, section, name), wrong)
        if wrong := checks[name](value):
            raise _mistake(_line(text, section, name), f"{name} {wrong}")


def _line(text: str, *names: str) -> int:
    """Where a setting is, or without names where the text stops being TOML. tomllib doesn't tell,
    so this reads one line more each time. What ends in the middle of a value can't be read."""
    lines = text.split("\n")
    start = 1
    for end in range(1, len(lines) + 1):
        try:
            found: Any = tomllib.loads("\n".join(lines[:end]))
        except tomllib.TOMLDecodeError:
            continue
        for name in names:
            found = found.get(name) if isinstance(found, dict) else None
        if names and found is not None:
            return start
        start = end + 1
    return min(start, len(lines))


def _mistake(line: int, what: str) -> SettingsError:
    return SettingsError(f"Line {line} of {_shown(path())}: {what}.")


def _shown(file: Path) -> str:
    home = Path.home()
    return f"~/{file.relative_to(home)}" if file.is_relative_to(home) else str(file)
