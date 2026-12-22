"""Finding and launching apps by name, and opening web addresses."""
from __future__ import annotations

import difflib
import re
import threading
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlsplit

APP_FOLDERS = (
    Path("/Applications"),
    Path("/System/Applications"),
    Path.home() / "Applications",
    Path("/System/Cryptexes/App/System/Applications"),  # Safari lives here
)
SINGLE_APPS = (Path("/System/Library/CoreServices/Finder.app"),)
ALIASES = {
    "vs code": "visual studio code", "vscode": "visual studio code",
    "system preferences": "system settings", "settings": "system settings",
    "preferences": "system settings",
}


class NoMatch(Exception):
    """No installed app fits, or several do."""


def norm(name: str) -> str:
    name = name.casefold().removesuffix(".app").removesuffix(" app")
    return " ".join(re.findall(r"\w+", name))


def match_app(spoken: str, names: Iterable[str]) -> str:
    """The one installed app meant by `spoken`. Raises NoMatch rather than guess between two."""
    names = list(names)
    wanted = norm(spoken)
    if not wanted:
        raise NoMatch("no app name given")
    by_norm = {norm(n): n for n in names}
    alias = ALIASES.get(wanted)
    for exact in (wanted, alias):
        if exact in by_norm:
            return by_norm[exact]
    squashed = {k.replace(" ", ""): v for k, v in by_norm.items()}
    if wanted.replace(" ", "") in squashed:
        return squashed[wanted.replace(" ", "")]
    words = set(wanted.split())
    containing = [n for k, n in by_norm.items() if words <= set(k.split())]
    if len(containing) == 1:
        return containing[0]
    if len(containing) > 1:
        raise NoMatch(f"several apps match {spoken!r}: {', '.join(sorted(containing)[:5])}")
    scored = sorted(
        ((difflib.SequenceMatcher(None, wanted, k).ratio(), n) for k, n in by_norm.items()),
        reverse=True,
    )
    if scored and scored[0][0] >= 0.8 and (len(scored) < 2 or scored[0][0] - scored[1][0] >= 0.1):
        return scored[0][1]
    raise NoMatch(f"no installed app called {spoken!r}")


def web_url(target: str) -> str | None:
    """The address if it is a plain http(s) one."""
    parts = urlsplit(target.strip())
    ok = parts.scheme.lower() in ("http", "https") and parts.hostname
    return target.strip() if ok and not re.search(r"\s", target.strip()) else None


def looks_like_path_or_scheme(target: str) -> bool:
    return bool(re.search(r"[/\\~]|^[a-z][a-z0-9+.\-]*:", target.strip(), re.IGNORECASE))


def installed(folders: Iterable[Path] = APP_FOLDERS) -> dict[str, Path]:
    """Names to app bundles: the file name and the name Finder shows in the user's language."""
    from AppKit import NSFileManager

    files = NSFileManager.defaultManager()
    out: dict[str, Path] = {}
    bundles = [p for p in SINGLE_APPS if p.exists()]
    for folder in folders:
        bundles += [*folder.glob("*.app"), *folder.glob("[!.]*/*.app")]
    for bundle in bundles:
        out.setdefault(bundle.stem, bundle)
        out.setdefault(str(files.displayNameAtPath_(str(bundle))).removesuffix(".app"), bundle)
    return out


def bundle_id(bundle: Path) -> str:
    from AppKit import NSBundle

    found = NSBundle.bundleWithPath_(str(bundle))
    return str(found.bundleIdentifier() or "") if found else ""


def launch(bundle: Path, timeout: float = 10) -> int:
    """Starts or activates an app; returns its pid. RuntimeError with the system's reason."""
    from AppKit import NSURL, NSWorkspace, NSWorkspaceOpenConfiguration

    done = threading.Event()
    result: dict[str, object] = {}

    def finished(app, error) -> None:
        result["pid"] = app.processIdentifier() if app else 0
        result["error"] = error.localizedDescription() if error else ""
        done.set()

    config = NSWorkspaceOpenConfiguration.configuration()
    config.setActivates_(True)
    NSWorkspace.sharedWorkspace().openApplicationAtURL_configuration_completionHandler_(
        NSURL.fileURLWithPath_(str(bundle)), config, finished
    )
    if not done.wait(timeout):
        raise TimeoutError(f"{bundle.stem} is taking long to start")
    if result["error"] or not result["pid"]:
        raise RuntimeError(str(result["error"] or f"could not open {bundle.stem}"))
    return int(result["pid"])


def open_url(url: str) -> bool:
    from AppKit import NSURL, NSWorkspace

    address = NSURL.URLWithString_(url)
    return address is not None and bool(NSWorkspace.sharedWorkspace().openURL_(address))
