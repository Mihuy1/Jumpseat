"""The user's settings: ~/.config/jumpseat/config.toml, or the file JUMPSEAT_CONFIG names.

A mistake in the file is an error with its line, never skipped."""
from __future__ import annotations

import ipaddress
import os
import re
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .never import Never, plain_app, site_host, words
from .voice.catalog import DEFAULT_SPEECH_MODEL, local_speech_model
from .voice.languages import language_code, normalize_languages

DEFAULT = Path.home() / ".config/jumpseat/config.toml"
GEMINI_HOST = "generativelanguage.googleapis.com"
GEMINI_ADDRESS = f"https://{GEMINI_HOST}/v1beta/openai"

TEMPLATE = f"""\
# Settings of Jumpseat. The Settings window writes this file and applies its changes at once.
# What you change here by hand is read at the next start.

use = "cloud"      # "cloud": a service on the internet. "local": a model on this Mac.
approve = "some"   # "some": ask before sending, buying, deleting. "nothing": never ask.
remember_seconds = 120  # how long "again" and the local model still know the last Request
remember_requests = 5   # how many earlier Requests a cloud model remembers (0 to 10; 0 is off)
remember_minutes = 10   # how long a cloud model remembers each Request (1 to 60 minutes)

# The cloud model. Your Request and the text of the Current window are sent to this address,
# and sometimes a picture of that window. Any service with an OpenAI-style interface can be used.
# Other services work too (change address, model and thinking, then run: jumpseat key;
# pick a model with vision support if you want screenshots to work):
#   OpenAI:     https://api.openai.com/v1     (API key, or auth = "chatgpt" with: jumpseat login)
#   OpenRouter: https://openrouter.ai/api/v1  (key, or sign in with: jumpseat login openrouter)
#   Cerebras:   https://api.cerebras.ai/v1    (e.g. thinking = "low" or "")
# Keys and sign-in tokens are not kept here. Store a key with: jumpseat key
[cloud]
address = "{GEMINI_ADDRESS}"
model = "gemini-3.5-flash-lite"
thinking = "minimal"      # none, minimal, low, medium, high or xhigh; "" for services without it
tier = ""                 # "priority": faster responses on Gemini (free on the free plan, else about 1.8× cost)
                          # or OpenAI Fast mode (about 2× API cost, or more of your ChatGPT plan limit).
# auth = "key"            # "key" (default) or "chatgpt" (Sign in with ChatGPT on https://api.openai.com/v1)

# The local model on this Mac. Used when use = "local".
# [local]
# model = "4b"            # "4b" (default, ~4 GB) or "9b" (~7 GB)

# The Speech model turns spoken words into text for Requests.
# "local" keeps audio on the Mac. "cloud" sends it to Google Gemini using a model ID.
[speech]
use = "local"
model = "{DEFAULT_SPEECH_MODEL}"
# languages = ["en"]     # Omit to use the Mac's language and keyboard settings.

# Apps and websites Jumpseat must stay out of, such as your bank. It doesn't open them, click or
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
LOOPBACK = re.compile(r"localhost|127\.0\.0\.1|\[::1\]", re.IGNORECASE | re.ASCII)
THINKING = ("", "none", "minimal", "low", "medium", "high", "xhigh")
AUTH = ("", "key", "chatgpt")
LOCAL_MODELS = ("4b", "9b")
APPROVE = ("some", "nothing")
OPENAI_ADDRESS = "https://api.openai.com/v1"


class SettingsError(Exception):
    """Something is wrong with the settings file. The message is for the user."""


@dataclass(frozen=True, slots=True)
class Cloud:
    address: str = GEMINI_ADDRESS
    model: str = "gemini-3.5-flash-lite"
    thinking: str = "minimal"
    tier: str = ""
    auth: str = ""

    @property
    def key_account(self) -> str:
        """A custom path on a named host must never inherit the named service's key."""
        host = self.host
        if service_for_address(self.address) is None and any(s.host == host for s in CLOUD_SERVICES):
            return f"custom:{host}"
        return host

    @property
    def host(self) -> str:
        """With the port, if there is one. The key is stored for this and sent nowhere else."""
        _, host, port, _ = ADDRESS.fullmatch(self.address).groups()
        return host.lower() + (f":{port}" if port else "")


@dataclass(frozen=True, slots=True)
class Local:
    model: str = "4b"


@dataclass(frozen=True, slots=True)
class Speech:
    use: str = "local"
    model: str = DEFAULT_SPEECH_MODEL
    languages: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class Settings:
    use: str = "cloud"
    cloud: Cloud = field(default_factory=Cloud)
    never: Never = field(default_factory=Never)
    local: Local = field(default_factory=Local)
    approve: str = "some"
    cloud_models: tuple[tuple[str, str], ...] = ()
    cloud_thinking: tuple[tuple[str, str], ...] = ()
    cloud_tiers: tuple[tuple[str, str], ...] = ()
    speech: Speech = field(default_factory=Speech)
    remember_seconds: int = 120  # how long "again" and a model on this Mac know the last Request; 0: not at all
    remember_requests: int = 5  # how many earlier Requests a cloud model remembers; 0: off
    remember_minutes: int = 10  # how long a cloud model remembers each Request, in minutes


def _remember_seconds(value: Any) -> str:
    return "" if type(value) is int and 0 <= value <= 3600 else "must be a number of seconds from 0 to 3600"


def _remember_requests(value: Any) -> str:
    return "" if type(value) is int and 0 <= value <= 10 else "must be a whole number from 0 to 10"


def _remember_minutes(value: Any) -> str:
    return "" if type(value) is int and 1 <= value <= 60 else "must be a number of minutes from 1 to 60"


def _use(value: Any) -> str:
    return "" if value in ("cloud", "local") else 'must be "cloud" or "local"'


def _approve(value: Any) -> str:
    return "" if value in APPROVE else 'must be "some" or "nothing"'


def _address(value: Any) -> str:
    found = ADDRESS.fullmatch(value) if isinstance(value, str) else None
    if not found or not 0 < int(found[3] or 443) < 65536:
        return 'must be a web address in quotes, such as "https://example.com/v1"'
    host = found[2].lower()
    if host.startswith("[") or re.fullmatch(r"[0-9.]+", host):
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            return "must be a web address with a valid IP address"
    elif len(host) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in host.split(".")
    ):
        return "must be a web address with a valid host name"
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


def _local_model(value: Any) -> str:
    return "" if value in LOCAL_MODELS else 'must be "4b" or "9b"'


def _texts(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _speech_languages(value: Any) -> str:
    if not _texts(value) or any(language_code(code) is None for code in value):
        return 'must be a list of ISO language codes in quotes, such as ["en", "fi"]'
    return ""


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
TOP: Checks = {"use": _use, "approve": _approve, "remember_seconds": _remember_seconds,
               "remember_requests": _remember_requests, "remember_minutes": _remember_minutes}
OLD = {"screen_list"}  # may still be in a file, and does nothing
SECTIONS: dict[str, Checks] = {
    "cloud": {"address": _address, "model": _model, "thinking": _thinking, "tier": _tier,
              "auth": _auth},
    "local": {"model": _local_model},
    "speech": {"use": _use, "model": _model, "languages": _speech_languages},
    "never": {"apps": _apps, "sites": _sites, "tab_words": _tab_words},
}


def path() -> Path:
    return Path(os.environ.get("JUMPSEAT_CONFIG") or DEFAULT)


def read_existing() -> Settings:
    """Read the current file without ever creating one during setup."""
    if not os.path.lexists(path()):
        return Settings()
    return load(create=False)


def load(*, create: bool = True) -> Settings:
    """Makes the file, with explanations in it, when there is none."""
    file = path()
    try:
        if create and not os.path.lexists(file):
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
        if name in OLD:
            continue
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
    cloud_raw = data.get("cloud", {})
    cloud_models_raw = cloud_raw.get("models")
    cloud_thinking_raw = cloud_raw.get("thinking_levels")
    cloud_tiers_raw = cloud_raw.get("tiers")
    cloud_data = {
        k: v for k, v in cloud_raw.items() if k not in ("models", "thinking_levels", "tiers")
    }
    cloud = Cloud(**cloud_data)
    if cloud.auth == "chatgpt" and not _is_openai_address(cloud.address):
        where = "address" if "address" in cloud_data else "auth"
        raise _mistake(_line(text, "cloud", where),
                       f'auth = "chatgpt" only works with address = "{OPENAI_ADDRESS}"')
    cloud_models = _canonical_cloud_models(cloud_models_raw or {})
    cloud_thinking = _canonical_cloud_thinking(cloud_thinking_raw or {})
    cloud_tiers = _canonical_cloud_tiers(cloud_tiers_raw or {})
    never = {name: tuple(v.strip() for v in values) for name, values in data.get("never", {}).items()}
    local = Local(**data.get("local", {}))
    speech_raw = data.get("speech", {})
    speech_use = speech_raw.get("use", "local")
    speech_model = speech_raw.get("model", DEFAULT_SPEECH_MODEL)
    if speech_use == "cloud" and "model" not in speech_raw:
        raise _mistake(_line(text, "speech"), '[speech] needs a model when use = "cloud"')
    if speech_use == "local":
        try:
            local_speech_model(speech_model)
        except KeyError:
            raise _mistake(_line(text, "speech", "model"),
                           f"{speech_model!r} is not a local Speech model ID") from None
    languages = normalize_languages(speech_raw["languages"]) if "languages" in speech_raw else None
    return Settings(
        data.get("use", "cloud"),
        cloud,
        Never(**never, file=_shown(path())),
        local,
        data.get("approve", "some"),
        cloud_models,
        cloud_thinking,
        cloud_tiers,
        Speech(speech_use, speech_model, languages),
        data.get("remember_seconds", 120),
        data.get("remember_requests", 5),
        data.get("remember_minutes", 10),
    )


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
        if section == "cloud" and name == "models":
            _check_cloud_models(text, value)
            continue
        if section == "cloud" and name == "thinking_levels":
            _check_cloud_thinking_levels(text, value)
            continue
        if section == "cloud" and name == "tiers":
            _check_cloud_tiers(text, value)
            continue
        if name not in checks:
            wrong = f"there is no setting {name!r} in [{section}], only {', '.join(checks)}"
            raise _mistake(_line(text, section, name), wrong)
        if wrong := checks[name](value):
            raise _mistake(_line(text, section, name), f"{name} {wrong}")


def _check_cloud_models(text: str, value: Any) -> None:
    if not isinstance(value, dict):
        raise _mistake(_line(text, "cloud", "models"), "models must be a section: [cloud.models]")
    for key, model in value.items():
        if key not in CLOUD_MODEL_KEYS:
            known = ", ".join(CLOUD_MODEL_KEYS)
            raise _mistake(
                _line(text, "cloud", "models", key),
                f"there is no setting {key!r} in [cloud.models], only {known}",
            )
        if wrong := _model(model):
            raise _mistake(_line(text, "cloud", "models", key), f"{key} {wrong}")


def _check_cloud_thinking_levels(text: str, value: Any) -> None:
    if not isinstance(value, dict):
        raise _mistake(
            _line(text, "cloud", "thinking_levels"),
            "thinking_levels must be a section: [cloud.thinking_levels]",
        )
    for model, thinking in value.items():
        if wrong := _model(model):
            raise _mistake(
                _line(text, "cloud", "thinking_levels", model),
                f"{model!r} {wrong}",
            )
        if wrong := _thinking(thinking):
            raise _mistake(
                _line(text, "cloud", "thinking_levels", model),
                f"{model} {wrong}",
            )


def _check_cloud_tiers(text: str, value: Any) -> None:
    if not isinstance(value, dict):
        raise _mistake(
            _line(text, "cloud", "tiers"),
            "tiers must be a section: [cloud.tiers]",
        )
    for model, tier in value.items():
        if wrong := _model(model):
            raise _mistake(
                _line(text, "cloud", "tiers", model),
                f"{model!r} {wrong}",
            )
        if wrong := _tier(tier):
            raise _mistake(
                _line(text, "cloud", "tiers", model),
                f"{model} {wrong}",
            )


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


@dataclass(frozen=True, slots=True)
class TestedModel:
    id: str
    label: str


@dataclass(frozen=True, slots=True)
class CloudService:
    """One named cloud service in the catalog shared by Settings and Onboarding."""

    id: str
    label: str
    address: str
    host: str
    default_model: str
    default_thinking: str
    tested_models: tuple[TestedModel, ...]
    auth_modes: tuple[str, ...] = ("key",)
    has_tier: bool = False
    hint: str = ""


CHATGPT_TESTED_MODELS = (
    TestedModel("gpt-6-luna", "gpt-6-luna (Default)"),
    TestedModel("gpt-6.1-terra", "gpt-6.1-terra"),
    TestedModel("gpt-6.1-sol", "gpt-6.1-sol"),
)


CLOUD_SERVICES: tuple[CloudService, ...] = (
    CloudService(
        id="gemini",
        label="Gemini",
        address=GEMINI_ADDRESS,
        host=GEMINI_HOST,
        default_model="gemini-3.5-flash-lite",
        default_thinking="minimal",
        tested_models=(
            TestedModel("gemini-3.5-flash-lite", "gemini-3.5-flash-lite (Default · fast)"),
            TestedModel("gemini-3.6-flash", "gemini-3.6-flash (More accurate)"),
        ),
        auth_modes=("key",),
        has_tier=True,
        hint="Tested models from our evals. Choose “Other model…” to try a newer one.",
    ),
    CloudService(
        id="openai",
        label="OpenAI",
        address=OPENAI_ADDRESS,
        host="api.openai.com",
        default_model="gpt-6-luna",
        default_thinking="low",
        tested_models=(
            TestedModel("gpt-6-luna", "gpt-6-luna (Default)"),
            TestedModel("gpt-5.4-mini", "gpt-5.4-mini"),
            TestedModel("gpt-5.4", "gpt-5.4"),
        ),
        auth_modes=("chatgpt", "key"),
        has_tier=True,
        hint="Tested OpenAI models. Choose “Other model…” for another vision model.",
    ),
    CloudService(
        id="openrouter",
        label="OpenRouter",
        address="https://openrouter.ai/api/v1",
        host="openrouter.ai",
        default_model="google/gemini-3.5-flash-lite",
        default_thinking="minimal",
        tested_models=(
            TestedModel("google/gemini-3.5-flash-lite",
                        "google/gemini-3.5-flash-lite (Recommended)"),
            TestedModel("openai/gpt-5.4-mini", "openai/gpt-5.4-mini (Vision)"),
        ),
        auth_modes=("oauth", "key"),
        hint="Tested picks on top. Choose “Other model…” to use another OpenRouter model.",
    ),
    CloudService(
        id="cerebras",
        label="Cerebras",
        address="https://api.cerebras.ai/v1",
        host="api.cerebras.ai",
        default_model="qwen-3.8-27b",
        default_thinking="low",
        tested_models=(
            TestedModel("qwen-3.8-27b", "qwen-3.8-27b (Tested · very fast)"),
        ),
        auth_modes=("key",),
        hint="Tested Cerebras picks on top. Choose “Other model…” for newly added models.",
    ),
)


def service_by_id(service_id: str) -> CloudService | None:
    return next((s for s in CLOUD_SERVICES if s.id == service_id), None)


def cloud_model_key(service_id: str, auth: str = "") -> str:
    """Key under [cloud.models] for remembering a service's last applied model."""
    if service_id == "openai" and auth == "chatgpt":
        return "openai_chatgpt"
    return service_id


CLOUD_MODEL_KEYS: tuple[str, ...] = tuple(
    key
    for svc in CLOUD_SERVICES
    for key in ((svc.id, "openai_chatgpt") if svc.id == "openai" else (svc.id,))
)


def cloud_model_key_for_cloud(cloud: Cloud) -> str | None:
    service = service_for_address(cloud.address)
    if service is None:
        return None
    return cloud_model_key(service.id, cloud.auth)


def _canonical_cloud_models(models: dict[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple((key, models[key]) for key in CLOUD_MODEL_KEYS if key in models)


def with_saved_cloud_model(
    saved_models: tuple[tuple[str, str], ...],
    *clouds: Cloud,
) -> tuple[tuple[str, str], ...]:
    """Returns saved_models updated with each named cloud's model (later clouds win)."""
    merged = dict(saved_models)
    for cloud in clouds:
        key = cloud_model_key_for_cloud(cloud)
        if key and cloud.model:
            merged[key] = cloud.model
    return _canonical_cloud_models(merged)


def _canonical_cloud_thinking(thinking: dict[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(thinking.items()))


def with_saved_cloud_thinking(
    saved_thinking: tuple[tuple[str, str], ...],
    *clouds: Cloud,
) -> tuple[tuple[str, str], ...]:
    """Returns saved_thinking updated with each cloud model's thinking level (later clouds win)."""
    merged = dict(saved_thinking)
    for cloud in clouds:
        if cloud.model:
            merged[cloud.model] = cloud.thinking
    return _canonical_cloud_thinking(merged)


def _canonical_cloud_tiers(tiers: dict[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(tiers.items()))


def with_saved_cloud_tier(
    saved_tiers: tuple[tuple[str, str], ...],
    *clouds: Cloud,
) -> tuple[tuple[str, str], ...]:
    """Returns saved_tiers updated with each tier-capable cloud model's tier (later clouds win)."""
    merged = dict(saved_tiers)
    for cloud in clouds:
        service = service_for_address(cloud.address)
        if service is not None and service.has_tier and cloud.model:
            merged[cloud.model] = cloud.tier
    return _canonical_cloud_tiers(merged)


def _norm_address(address: str) -> str:
    scheme, _, rest = address.strip().rstrip("/").partition("://")
    host, sep, tail = rest.partition("/")
    return scheme.lower() + "://" + host.lower() + sep + tail


def service_for_address(address: str) -> CloudService | None:
    target = _norm_address(address)
    return next((s for s in CLOUD_SERVICES if _norm_address(s.address) == target), None)


def validate_cloud(cloud: Cloud) -> dict[str, str]:
    """Field -> user-facing error message for a Cloud draft. Empty dict means valid."""
    errors: dict[str, str] = {}
    for name, value in (
        ("address", cloud.address),
        ("model", cloud.model),
        ("thinking", cloud.thinking),
        ("tier", cloud.tier),
        ("auth", cloud.auth),
    ):
        if wrong := SECTIONS["cloud"][name](value):
            errors[name] = f"{name} {wrong}"
    if (
        "address" not in errors
        and "auth" not in errors
        and cloud.auth == "chatgpt"
        and not _is_openai_address(cloud.address)
    ):
        errors["address"] = f'auth = "chatgpt" only works with address = "{OPENAI_ADDRESS}"'
    return errors


def validate_local(local: Local) -> dict[str, str]:
    """Field -> user-facing error message for a Local draft. Empty dict means valid."""
    errors: dict[str, str] = {}
    if wrong := SECTIONS["local"]["model"](local.model):
        errors["model"] = f"model {wrong}"
    return errors


def _toml_str(value: str) -> str:
    out = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _toml_list(values: tuple[str, ...]) -> str:
    return "[" + ", ".join(_toml_str(v) for v in values) + "]"


def format_toml(settings: Settings) -> str:
    """Canonical commented TOML. Never contains API keys or sign-in tokens."""
    cloud = settings.cloud
    never = settings.never
    lines = [
        "# Settings of Jumpseat. The Settings window writes this file and applies its changes at once.",
        "# What you change here by hand is read at the next start.",
        "",
        f"use = {_toml_str(settings.use)}  # \"cloud\": internet service. \"local\": on this Mac.",
        f'approve = {_toml_str(settings.approve)}  # "some": ask before sending, buying, deleting. "nothing": never ask.',
        f'remember_seconds = {settings.remember_seconds}  # how long "again" and the local model still know the last Request',
        f"remember_requests = {settings.remember_requests}  # how many earlier Requests a cloud model remembers (0 to 10; 0 is off)",
        f"remember_minutes = {settings.remember_minutes}  # how long a cloud model remembers each Request (1 to 60 minutes)",
        "",
        "# The cloud model. Your Request and the text of the Current window are sent to this",
        "# address, and sometimes a picture of that window.",
        "# Keys and sign-in tokens are not kept here. Store a key in Settings or: jumpseat key",
        "[cloud]",
        f"address = {_toml_str(cloud.address)}",
        f"model = {_toml_str(cloud.model)}",
        f"thinking = {_toml_str(cloud.thinking)}  # none, minimal, low, medium, high, xhigh, or \"\"",
        f"tier = {_toml_str(cloud.tier)}  # \"priority\" (Gemini / OpenAI) or \"\"",
    ]
    if cloud.auth:
        lines.append(f"auth = {_toml_str(cloud.auth)}  # \"key\" or \"chatgpt\"")
    else:
        lines.append('# auth = "key"  # "key" (default) or "chatgpt" (Sign in with ChatGPT)')
    if settings.cloud_models:
        lines.extend([
            "",
            "# Last applied model per cloud service (remembered when switching services).",
            "[cloud.models]",
            *(f"{key} = {_toml_str(model)}" for key, model in settings.cloud_models),
        ])
    if settings.cloud_thinking:
        lines.extend([
            "",
            "# Last applied thinking level per model (remembered when switching models or services).",
            "[cloud.thinking_levels]",
            *(f"{_toml_str(model)} = {_toml_str(thinking)}" for model, thinking in settings.cloud_thinking),
        ])
    if settings.cloud_tiers:
        lines.extend([
            "",
            "# Last applied speed tier / Fast mode per model (remembered when switching models or services).",
            "[cloud.tiers]",
            *(f"{_toml_str(model)} = {_toml_str(tier)}" for model, tier in settings.cloud_tiers),
        ])
    local = settings.local
    lines.extend([
        "",
        '# The local model on this Mac. Used when use = "local".',
        "[local]",
        f'model = {_toml_str(local.model)}  # "4b" (~4 GB, default) or "9b" (~7 GB)',
    ])
    lines.extend([
        "",
        "# The Speech model turns spoken words into text for Requests.",
        "[speech]",
        f"use = {_toml_str(settings.speech.use)}",
        f"model = {_toml_str(settings.speech.model)}",
    ])
    if settings.speech.languages is not None:
        lines.append(f"languages = {_toml_list(settings.speech.languages)}")
    else:
        lines.append('# languages = ["en"]  # Omit to use the Mac’s language and keyboard settings.')
    lines.extend([
        "",
        "# Apps and websites Jumpseat must stay out of, such as your bank.",
        "# Password managers, Terminal and permission prompts are always blocked.",
        "[never]",
        "# The whole name, as in the Dock, or the app's id.",
        f"apps = {_toml_list(never.apps)}" if never.apps
        else '# apps = ["Discord", "com.apple.MobileSMS"]',
        '# "mybank.example" covers subdomains and hides matching tabs too.',
        f"sites = {_toml_list(never.sites)}" if never.sites
        else '# sites = ["mybank.example"]',
        "# More words that hide a tab (only hides tabs; address above blocks the page itself).",
        f"tab_words = {_toml_list(never.tab_words)}" if never.tab_words
        else '# tab_words = ["Netbank"]',
        "",
    ])
    return "\n".join(lines)


def save(settings: Settings) -> Path:
    """Validates and atomically writes canonical TOML to the configured settings path."""
    text = format_toml(settings)
    parse(text)
    file = path()
    tmp: Path | None = None
    try:
        file = Path(os.path.realpath(file))  # a symlink, as in a dotfiles folder, stays one
        file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=file.parent, prefix=".config-", suffix=".tmp",
            delete=False,
        ) as handle:
            tmp = Path(handle.name)
            handle.write(text)
        os.replace(tmp, file)
    except OSError as error:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise SettingsError(
            f"Could not save the settings in {_shown(path())}: {error.strerror}."
        ) from error
    return path()


def _shown(file: Path) -> str:
    home = Path.home()
    return f"~/{file.relative_to(home)}" if file.is_relative_to(home) else str(file)
