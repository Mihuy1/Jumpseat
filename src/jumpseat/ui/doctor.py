"""Checks what Jumpseat needs and says in plain words what to fix. Shows no window of its own and
never downloads anything.

Cloud checks read the keys, for which macOS may ask to unlock the Keychain, and make one small call
per configured cloud model. The calls carry no screen content or recordings."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING

from ..diagnostics import redacted
from ..settings import Cloud, Settings, SettingsError, Speech, read_existing
from ..settings import load as load_settings
from ..voice.catalog import local_speech_model

if TYPE_CHECKING:
    import httpx

log = logging.getLogger(__name__)

SETTINGS = "System Settings > Privacy & Security > "
SILERO_GB = 0.1  # estimated budget for local silence trimming with Cloud Speech models
TRY_MESSAGES = [{"role": "user", "content": "Set ok to true."}]
TRY_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


class CheckState(Enum):
    """What `ok` alone doesn't say. Screens go by this, never by the words of a Check."""

    WILL_ASK = auto()  # macOS has not asked the user yet
    DOWNLOADED = auto()
    NOT_DOWNLOADED = auto()
    UNKNOWN = auto()  # could not be measured


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    required: bool = True
    state: CheckState | None = None
    free_gb: float | None = None  # measured memory


@dataclass(frozen=True, slots=True)
class CheckFailure:
    """The checks could not be run, so there is no Check to show."""

    message: str  # the first line of the error


def run_checks(checker: Callable[[], list[Check]]) -> list[Check] | CheckFailure:
    """What `checker` found, or why it could not look. For a worker thread of a screen."""
    try:
        return list(checker())
    except Exception as error:
        log.exception("Checking permissions and system failed")
        return CheckFailure(str(error).strip().partition("\n")[0] or type(error).__name__)


def host_app() -> str:
    """macOS gives permissions to the app Jumpseat was started from, not to Jumpseat."""
    names = {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "vscode": "Visual Studio Code",
             "ghostty": "Ghostty", "WezTerm": "WezTerm", "WarpTerminal": "Warp"}
    program = os.environ.get("TERM_PROGRAM", "")
    return names.get(program, "the app you started Jumpseat from")


def check_permissions() -> list[Check]:
    if sys.platform != "darwin":
        return []
    import ApplicationServices
    import Quartz

    from ..voice.mic import permission

    app = host_app()
    microphone = permission()

    def check(name: str, ok: bool, page: str, why: str, required: bool = True) -> Check:
        fix = f"Turn on {app} in {SETTINGS}{page}, then restart Jumpseat. {why}"
        return Check(name, ok, "allowed" if ok else "not allowed", fix, required)

    checks = [
        check("Accessibility", bool(ApplicationServices.AXIsProcessTrusted()), "Accessibility",
              "It is needed to read and press buttons."),
        check("Screen recording", bool(Quartz.CGPreflightScreenCaptureAccess()),
              "Screen & System Audio Recording",
              "It is needed to find things apps don’t describe.", required=False),
    ]
    if microphone == "unknown":
        checks.append(Check("Microphone", True, "macOS will ask the first time you talk",
                            state=CheckState.WILL_ASK))
    else:
        checks.append(check("Microphone", microphone == "granted", "Microphone",
                            "Without it you can still type requests.", required=False))
    return checks


def available_disk_gb() -> float | None:
    """Free space on the volume that will hold the Hugging Face model cache."""
    from huggingface_hub.constants import HF_HUB_CACHE

    folder = Path(HF_HUB_CACHE).expanduser().absolute()
    try:
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        return shutil.disk_usage(folder).free / 1e9
    except OSError:
        return None


def active_local_model(model: str) -> str:
    if os.environ.get("JUMPSEAT_MODEL_REPO"):
        return model  # No preset size estimate for a custom repository.
    return (os.environ.get("JUMPSEAT_MODEL") or model).lower()


def speech_needed_gb(speech: Speech) -> float:
    return SILERO_GB if speech.use == "cloud" else local_speech_model(speech.model).ram_gb


def local_needed_gb(model: str = "4b", speech: Speech | None = None) -> float:
    return (7.0 if model == "9b" else 4.0) + speech_needed_gb(speech or Speech())


def _configured_local_model() -> str:
    try:
        return read_existing().local.model
    except SettingsError:
        return "4b"


def missing_model_files(model: str | None = None) -> list[str]:
    from ..model.server import configured_model_files, model_files
    from ..voice.native import cached

    files = (
        model_files(model)
        if model is not None
        else configured_model_files(_configured_local_model())
    )
    return [name for name in (files.model, files.mmproj) if not cached((files.repo, name))]


def check_model(model: str | None = None) -> Check:
    from ..model.client import ModelError

    try:
        missing = missing_model_files(model)
    except ModelError as error:
        return Check("Model", False, "settings are wrong", str(error))
    if missing:
        return Check("Model", False, f"not downloaded yet ({', '.join(missing)})",
                     "Start jumpseat with an internet connection; it downloads once.")
    return Check("Model", True, "downloaded")


def check_server() -> Check:
    """Looks in the same places as model.server.find_binary, without its download."""
    from ..model import server

    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    custom = os.environ.get("JUMPSEAT_LLAMA_SERVER")
    vendored = Path(server.__file__).parents[3] / "vendor/llama.cpp" / name
    downloaded = server.cache_dir() / f"llama.cpp-{server.BUILD}"
    if not (custom or vendored.is_file() or shutil.which(name) or any(downloaded.rglob(name))):
        return Check("Model server", False, "llama-server is not installed yet",
                     "Start jumpseat with an internet connection; it downloads once.")
    try:
        path = server.find_binary()
        run = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=20,
                             check=False)
    except (server.ModelError, OSError, subprocess.TimeoutExpired) as error:
        return Check("Model server", False, "does not start", str(error))
    found = re.search(r"version: \S+.*", run.stdout + run.stderr)
    if run.returncode:
        return Check("Model server", False, f"does not start (code {run.returncode})",
                     f"Delete {path} and start jumpseat to get a fresh copy.")
    return Check("Model server", True, found[0] if found else str(path))


def check_cloud(service: Cloud) -> Check:
    """One call through the client that requests use, so that a wrong key, sign-in, address, model
    or thinking setting shows here."""
    from ..model.client import Model, ModelError

    used = (f"{service.model} at {service.host} (ChatGPT)"
            if service.auth == "chatgpt" else f"{service.model} at {service.host}")
    try:
        model = Model.open_cloud(service)
    except ModelError as error:
        return Check("Model", False, f"{used}, not tried", str(error))
    try:
        model.complete(TRY_MESSAGES, TRY_SCHEMA)
    except ModelError as error:
        return Check("Model", False, f"{used} does not work", str(error))
    return Check("Model", True, f"{used} answers")


def check_speech(speech: Speech) -> Check:
    from ..voice import native

    local = local_speech_model(speech.model) if speech.use == "local" else None
    title = f"{local.name} (Local)" if local else f"{speech.model} (Cloud)"
    try:
        native.library()
    except Exception as error:
        log.warning("Loading local speech support failed: %s", type(error).__name__,
                    exc_info=redacted(error))
        return Check("Speech model", False, f"{title} · local speech support could not load ({error})",
                     "Run uv sync and try again.", required=False)
    weights = native.cached(local.files) if local else None
    vad = native.cached(native.VAD)
    if local and not weights:
        detail = "not downloaded yet"
    elif not vad:
        detail = "silence detector not downloaded yet"
    else:
        detail = "downloaded" if local else "configured"
    if not vad or (local and not weights):
        return Check("Speech model", False, f"{title} · {detail}",
                     "Start Jumpseat with an internet connection to download the missing files.",
                     required=False, state=CheckState.NOT_DOWNLOADED)
    return Check("Speech model", True, f"{title} · {detail}", required=False,
                 state=CheckState.DOWNLOADED if local else None)


def check_cloud_speech(speech: Speech, *, transport: httpx.BaseTransport | None = None) -> Check:
    """Check Gemini credentials, model reachability, and generateContent support."""
    from ..voice import gemini
    from ..voice.audio import VoiceError

    name = "Speech model connection"
    used = f"{speech.model} at Google Gemini"
    try:
        model = gemini.GeminiSpeechModel(speech, inferred_languages=(), transport=transport)
        try:
            model.probe()
        finally:
            model.close()
    except VoiceError as error:
        return Check(name, False, f"{used} is unavailable", str(error), required=False)
    return Check(name, True, f"{used} is reachable", required=False)


def check_memory(needed: float, *, local_agent: bool = False) -> Check:
    free = available_gb()
    if free is None:
        return Check("Memory", True, f"could not be measured, about {needed:g} GB needed",
                     required=False, state=CheckState.UNKNOWN)
    ok = free >= needed
    otherwise = "everything will be slow" if local_agent else "the Speech model may not load"
    return Check("Memory", ok, f"{free:.1f} GB can be used now, about {needed:g} GB needed",
                 f"Close some apps before starting, or {otherwise}.", required=False, free_gb=free)


def available_gb() -> float | None:
    """What could be used without swapping: free pages and pages macOS drops when asked."""
    if sys.platform != "darwin":
        return None
    try:
        text = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5,
                              check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_vm_stat(text)


def parse_vm_stat(text: str) -> float | None:
    size = re.search(r"page size of (\d+) bytes", text)
    pages = {k: int(v) for k, v in re.findall(r"^(.+?):\s+(\d+)\.$", text, re.MULTILINE)}
    if not size or "Pages free" not in pages:
        return None
    usable = pages["Pages free"] + pages.get("Pages speculative", 0) + pages.get(
        "File-backed pages", 0)
    return usable * int(size[1]) / 1e9


def check_system(use: str | None = None) -> list[Check]:
    """Permissions, speech, and memory checks without touching the network or Keychain."""
    try:
        settings = read_existing()
    except SettingsError:
        settings = Settings()
    return [*check_permissions(), *_speech_and_memory(settings, use or settings.use)]


def _speech_and_memory(settings: Settings, use: str) -> list[Check]:
    needed = (
        local_needed_gb(active_local_model(settings.local.model), settings.speech)
        if use == "local" else speech_needed_gb(settings.speech)
    )
    return [check_speech(settings.speech), check_memory(needed, local_agent=use == "local")]


def check_all() -> list[Check]:
    try:
        settings = load_settings()
    except SettingsError as error:  # which model is meant is not known, so none is checked
        settings = Settings()
        model = [Check("Settings", False, str(error), "The model is checked once this is right.")]
    else:
        if settings.use == "cloud":
            model = [check_cloud(settings.cloud)]
        else:
            model = [check_model(), check_server()]
        if settings.speech.use == "cloud":
            model.append(check_cloud_speech(settings.speech))
    return [*check_permissions(), *model, *_speech_and_memory(settings, settings.use)]


def report(checks: list[Check]) -> tuple[str, bool]:
    """The text to print, and whether everything required is there."""
    width = max(len(c.name) for c in checks)
    lines = []
    for c in checks:
        mark = "ok     " if c.ok else "FIX    " if c.required else "warning"
        lines.append(f"{mark}  {c.name:<{width}}  {c.detail}")
        if not c.ok and c.fix:
            lines.append(f"{'':9}{'':{width}}  {c.fix}")
    ready = all(c.ok for c in checks if c.required)
    lines += ["", "Everything needed is in place." if ready
              else "Fix the lines marked FIX, then run this again."]
    return "\n".join(lines), ready
