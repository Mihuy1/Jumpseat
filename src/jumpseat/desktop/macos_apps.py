"""Finding and launching apps by name, and opening web addresses."""
from __future__ import annotations

import functools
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

# Websites installed as apps, by Chromium browsers and by Safari.
WEB_APPS = re.compile(
    r"(com\.google\.chrome|org\.chromium|com\.microsoft\.edgemac|com\.brave\.browser|com\.vivaldi)"
    r".*\.app\.|com\.apple\.safari\.webapp", re.IGNORECASE)
MAKERS = {"google", "microsoft", "adobe", "mozilla", "apple"}


class NoMatch(Exception):
    """No installed app fits, or several do."""


def norm(name: str) -> str:
    name = name.casefold().removesuffix(".app").removesuffix(" app")
    return " ".join(re.findall(r"\w+", name))


def match_app(spoken: str, names: Iterable[str]) -> str:
    """The app with this name. Raises NoMatch rather than take a similar one: Gmail is not Mail.
    A maker's name in front and an edition in brackets may be left out: "Chrome", "T3 Code"."""
    names = list(names)
    wanted = norm(spoken)
    wanted = ALIASES.get(wanted, wanted)
    if not wanted:
        raise NoMatch("no app name given")
    for short in (norm, _without_edition, _without_maker):
        found = [n for n in names if short(n).replace(" ", "") == wanted.replace(" ", "")]
        if len(found) == 1 or found and short is norm:
            return found[0]
        if found:
            raise NoMatch(f"several apps match {spoken!r}: {', '.join(sorted(found)[:5])}")
    raise NoMatch(f"no installed app called {spoken!r}")


def _without_edition(name: str) -> str:
    return norm(re.sub(r"\(.*?\)", "", name))


def _without_maker(name: str) -> str:
    maker, _, rest = _without_edition(name).partition(" ")
    return rest if maker in MAKERS else ""


def web_url(target: str) -> str | None:
    """The address if it is a plain http(s) one."""
    parts = urlsplit(target.strip())
    ok = parts.scheme.lower() in ("http", "https") and parts.hostname
    return target.strip() if ok and not re.search(r"\s", target.strip()) else None


def looks_like_path_or_scheme(target: str) -> bool:
    return bool(re.search(r"[/\\~]|^[a-z][a-z0-9+.\-]*:", target.strip(), re.IGNORECASE))


def installed(folders: Iterable[Path] = APP_FOLDERS) -> dict[str, Path]:
    """Names to app bundles: the file name and the name Finder shows in the user's language.
    Running apps come first, wherever they are, and "default browser" is the user's own."""
    from AppKit import NSFileManager

    files = NSFileManager.defaultManager()
    out: dict[str, Path] = {}
    bundles = running() + [p for p in SINGLE_APPS if p.exists()]
    for folder in folders:
        bundles += [*folder.glob("*.app"), *folder.glob("[!.]*/*.app")]
    for bundle in bundles:
        out.setdefault(bundle.stem, bundle)
        out.setdefault(str(files.displayNameAtPath_(str(bundle))).removesuffix(".app"), bundle)
    if browser := default_browser():
        out["default browser"] = browser
    return out


def running() -> list[Path]:
    """Apps with a Dock icon."""
    from AppKit import NSApplicationActivationPolicyRegular, NSWorkspace

    return [
        Path(str(app.bundleURL().path()))
        for app in NSWorkspace.sharedWorkspace().runningApplications()
        if app.activationPolicy() == NSApplicationActivationPolicyRegular and app.bundleURL()
    ]


def default_browser() -> Path | None:
    from AppKit import NSURL, NSWorkspace

    found = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(
        NSURL.URLWithString_("https://example.com")
    )
    return Path(str(found.path())) if found else None


def bundle_id(bundle: Path) -> str:
    from AppKit import NSBundle

    found = NSBundle.bundleWithPath_(str(bundle))
    return str(found.bundleIdentifier() or "") if found else ""


@functools.lru_cache(maxsize=512)
def names(bundle: Path) -> tuple[str, ...]:
    """All it is called: on disk, in the Dock, and what it calls itself. Visual Studio Code calls
    itself Code."""
    from AppKit import NSBundle, NSFileManager

    shown = str(NSFileManager.defaultManager().displayNameAtPath_(str(bundle)))
    found = NSBundle.bundleWithPath_(str(bundle))
    own = [found.objectForInfoDictionaryKey_(key) if found else None
           for key in ("CFBundleDisplayName", "CFBundleName")]
    return tuple(dict.fromkeys(
        str(n).removesuffix(".app") for n in (bundle.stem, shown, *own) if n))


@functools.lru_cache(maxsize=512)
def shows_websites(bundle: Path) -> bool:
    """A browser, or a website installed as an app: what is in its window is somebody's page."""
    return is_browser(bundle) or bool(WEB_APPS.match(bundle_id(bundle)))


def is_browser(bundle: Path) -> bool:
    """Some other apps claim web addresses too, but only browsers take over a page from another device."""
    from AppKit import NSBundle

    found = NSBundle.bundleWithPath_(str(bundle))
    info = found.infoDictionary() if found else {}
    return "NSUserActivityTypeBrowsingWeb" in (info.get("NSUserActivityTypes") or ())


def launch(bundle: Path, url: str = "", timeout: float = 10) -> int:
    """Starts or activates an app, with a web address if there is one; returns its pid. RuntimeError
    with the system's reason."""
    from AppKit import NSURL, NSWorkspace, NSWorkspaceOpenConfiguration

    done = threading.Event()
    result: dict[str, object] = {}

    def finished(app, error) -> None:
        result["pid"] = app.processIdentifier() if app else 0
        result["error"] = error.localizedDescription() if error else ""
        done.set()

    config = NSWorkspaceOpenConfiguration.configuration()
    config.setActivates_(True)
    system, app = NSWorkspace.sharedWorkspace(), NSURL.fileURLWithPath_(str(bundle))
    if url:
        address = NSURL.URLWithString_(url)
        if address is None:
            raise RuntimeError(f"could not open {url}")
        system.openURLs_withApplicationAtURL_configuration_completionHandler_([address], app, config, finished)
    else:
        system.openApplicationAtURL_configuration_completionHandler_(app, config, finished)
    if not done.wait(timeout):
        raise TimeoutError(f"{bundle.stem} is taking long to start")
    if result["error"] or not result["pid"]:
        raise RuntimeError(str(result["error"] or f"could not open {bundle.stem}"))
    return int(result["pid"])


def open_url(url: str) -> bool:
    from AppKit import NSURL, NSWorkspace

    address = NSURL.URLWithString_(url)
    return address is not None and bool(NSWorkspace.sharedWorkspace().openURL_(address))
