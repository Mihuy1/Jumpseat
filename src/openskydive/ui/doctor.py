"""Checks what OpenSkydive needs and says in plain words what to fix. Shows no window of its own and
never downloads anything.

With the cloud model it reads the key, for which macOS may ask to unlock the Keychain, and makes one
tiny call to the service, with nothing from the screen in it."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ..settings import Cloud, SettingsError, read_existing
from ..settings import load as load_settings

SETTINGS = "System Settings > Privacy & Security > "
SPEECH_GB = 1.0  # speech with its model, rounded up
NEEDED_GB = 4.0 + SPEECH_GB  # a model on this Mac takes about 4 GB more
TRY_MESSAGES = [{"role": "user", "content": "Set ok to true."}]
TRY_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    required: bool = True


def host_app() -> str:
    """macOS gives permissions to the app OpenSkydive was started from, not to OpenSkydive."""
    names = {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "vscode": "Visual Studio Code",
             "ghostty": "Ghostty", "WezTerm": "WezTerm", "WarpTerminal": "Warp"}
    program = os.environ.get("TERM_PROGRAM", "")
    return names.get(program, "the app you started OpenSkydive from")


def check_permissions() -> list[Check]:
    if sys.platform != "darwin":
        return []
    import ApplicationServices
    import Quartz

    from ..voice.mic import permission

    app = host_app()
    microphone = permission()

    def check(name: str, ok: bool, page: str, why: str, required: bool = True) -> Check:
        fix = f"Turn on {app} in {SETTINGS}{page}, then restart OpenSkydive. {why}"
        return Check(name, ok, "allowed" if ok else "not allowed", fix, required)

    checks = [
        check("Accessibility", bool(ApplicationServices.AXIsProcessTrusted()), "Accessibility",
              "It is needed to read and press buttons."),
        check("Screen recording", bool(Quartz.CGPreflightScreenCaptureAccess()),
              "Screen & System Audio Recording",
              "It is needed to find things apps don’t describe.", required=False),
    ]
    if microphone == "unknown":
        checks.append(Check("Microphone", True, "macOS will ask the first time you talk"))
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
    if os.environ.get("OPENSKYDIVE_MODEL_REPO"):
        return model  # No preset size estimate for a custom repository.
    return (os.environ.get("OPENSKYDIVE_MODEL") or model).lower()


def local_needed_gb(model: str = "4b") -> float:
    return (7.0 if model == "9b" else 4.0) + SPEECH_GB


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
                     "Start openskydive with an internet connection; it downloads once.")
    return Check("Model", True, "downloaded")


def check_server() -> Check:
    """Looks in the same places as model.server.find_binary, without its download."""
    from ..model import server

    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    custom = os.environ.get("OPENSKYDIVE_LLAMA_SERVER")
    vendored = Path(server.__file__).parents[3] / "vendor/llama.cpp" / name
    downloaded = server.cache_dir() / f"llama.cpp-{server.BUILD}"
    if not (custom or vendored.is_file() or shutil.which(name) or any(downloaded.rglob(name))):
        return Check("Model server", False, "llama-server is not installed yet",
                     "Start openskydive with an internet connection; it downloads once.")
    try:
        path = server.find_binary()
        run = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=20,
                             check=False)
    except (server.ModelError, OSError, subprocess.TimeoutExpired) as error:
        return Check("Model server", False, "does not start", str(error))
    found = re.search(r"version: \S+.*", run.stdout + run.stderr)
    if run.returncode:
        return Check("Model server", False, f"does not start (code {run.returncode})",
                     f"Delete {path} and start openskydive to get a fresh copy.")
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


def check_speech() -> Check:
    from ..voice import native

    try:
        native.library()
    except Exception as error:  # noqa: BLE001 - whatever breaks a native import
        return Check("Speech", False, f"transcribe-cpp does not load ({error})", "Run: uv sync",
                     required=False)
    if not all(native.cached(m) for m in (native.SPEECH, native.VAD)):
        return Check("Speech", False, "model not downloaded yet",
                     "Start openskydive with an internet connection; it downloads once.",
                     required=False)
    return Check("Speech", True, "downloaded")


def check_memory(needed: float = NEEDED_GB) -> Check:
    free = available_gb()
    if free is None:
        return Check("Memory", True, "could not be measured", required=False)
    ok = free >= needed
    otherwise = "everything will be slow" if needed > SPEECH_GB else "speech may not load"
    return Check("Memory", ok, f"{free:.1f} GB can be used now, about {needed:.0f} GB needed",
                 f"Close some apps before starting, or {otherwise}.", required=False)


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
    local_model = "4b"
    if use is None:
        try:
            loaded = read_existing()
            use = loaded.use
            local_model = loaded.local.model
        except SettingsError:
            use = "cloud"
    elif use == "local":
        local_model = _configured_local_model()
    needed = local_needed_gb(active_local_model(local_model)) if use == "local" else SPEECH_GB
    return [*check_permissions(), check_speech(), check_memory(needed)]


def check_all() -> list[Check]:
    needed = SPEECH_GB
    try:
        settings = load_settings()
    except SettingsError as error:  # which model is meant is not known, so none is checked
        model = [Check("Settings", False, str(error), "The model is checked once this is right.")]
    else:
        if settings.use == "cloud":
            model = [check_cloud(settings.cloud)]
        else:
            model, needed = [check_model(), check_server()], local_needed_gb(active_local_model(settings.local.model))
    return [*check_permissions(), *model, check_speech(), check_memory(needed)]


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
