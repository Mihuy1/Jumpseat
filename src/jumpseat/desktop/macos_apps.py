"""Finding and launching apps by name, and opening web addresses."""
from __future__ import annotations

import functools
import plistlib
import re
import threading
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit
from xml.parsers.expat import ExpatError

APP_FOLDERS = (
    Path("/Applications"),
    Path("/System/Applications"),
    Path.home() / "Applications",
    Path("/System/Cryptexes/App/System/Applications"),  # Safari lives here
)
SINGLE_APPS = (Path("/System/Library/CoreServices/Finder.app"),)
CATALOG_SECONDS = 60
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
# What people call an app that has another name on disk. By bundle ID, so that no other app gets the name.
OTHER_NAMES = {"com.apple.podcasts": ("Apple Podcasts",)}


class NoMatch(Exception):
    """No installed app fits, or several do."""


class Several(NoMatch):
    """Several apps fit the name."""


def norm(name: str) -> str:
    name = name.casefold().removesuffix(".app").removesuffix(" app")
    return " ".join(re.findall(r"\w+", name))


def match_app(spoken: str, names: Iterable[str]) -> str:
    """The app with this name. Raises NoMatch rather than take a similar one: Gmail is not Mail.
    A maker's name in front and an edition in brackets may be left out: "Chrome", "T3 Code"."""
    catalog = names if isinstance(names, Mapping) else None
    names = list(names)
    wanted = norm(spoken)
    wanted = ALIASES.get(wanted, wanted)
    if not wanted:
        raise NoMatch("no app name given")
    for short in (norm, _without_edition, _without_maker):
        found = [n for n in names if short(n).replace(" ", "") == wanted.replace(" ", "")]
        # Finder and the bundle may give the same app two names. Distinct bundles
        # whose names collapse to the same spelling are ambiguous even on the first pass.
        if len(found) == 1 or found and catalog is not None and len({catalog[n] for n in found}) == 1:
            return found[0]
        if found:
            raise Several(f"several apps match {spoken!r}: {', '.join(sorted(found)[:5])}")
    raise NoMatch(f"no installed app called {spoken!r}")


def whole_name(spoken: str, names: Iterable[str]) -> bool:
    """Instant Actions require intact words even if the ordinary app lookup joins them."""
    if spoken == "default browser":
        return True
    wanted = norm(spoken)
    wanted = ALIASES.get(wanted, wanted)
    literal = spoken.casefold().removesuffix(".app")
    if re.search(r"[^\w ]", literal):
        return any(literal == " ".join(name.casefold().split()) for name in names)
    return any(wanted in (norm(name), _without_edition(name), _without_maker(name)) for name in names)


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
    """Names to app bundles: the file name, the name Finder shows in the user's language, and what the app calls itself.
    Running apps come first, wherever they are, and "default browser" is the user's own."""
    out: dict[str, Path] = {}
    active = running()
    for bundle in active:
        for name in _names(bundle).shown:
            out.setdefault(name, bundle)
    dirs = tuple(folders)
    for name, bundle in _folder_entries(dirs, _folder_stamps(dirs), int(time.monotonic() // CATALOG_SECONDS)):
        out.setdefault(name, bundle)
    for bundle in active:
        for name in _names(bundle).other:
            out.setdefault(name, bundle)
    if browser := default_browser():
        out["default browser"] = browser
    return out


def _folder_stamps(folders: tuple[Path, ...]) -> tuple[int | None, ...]:
    """Modification times of the app folders, so installing or removing a top-level app refreshes the catalog at once."""
    stamps: list[int | None] = []
    for folder in folders:
        try:
            stamps.append(folder.stat().st_mtime_ns)
        except OSError:
            stamps.append(None)
    return tuple(stamps)


@functools.lru_cache(maxsize=8)
def _folder_entries(folders: tuple[Path, ...], stamps: tuple[int | None, ...], period: int) -> tuple[tuple[str, Path], ...]:
    """Share the folder scan across nearby lookups. Other names come last, so an app that really has the name keeps it."""
    bundles = [p for p in SINGLE_APPS if p.exists()]
    for folder in folders:
        bundles += [*folder.glob("*.app"), *folder.glob("[!.]*/*.app")]
    found = [(bundle, _names(bundle)) for bundle in bundles]
    return (*((name, bundle) for bundle, its in found for name in its.shown),
            *((name, bundle) for bundle, its in found for name in its.other))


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
    """Read the installed identity from disk, including after a bundle has been replaced."""
    for info in (bundle / "Contents/Info.plist", bundle / "Info.plist"):
        try:
            with info.open("rb") as stream:
                data = plistlib.load(stream)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, ExpatError):
            return ""
        if isinstance(data, dict) and isinstance(app_id := data.get("CFBundleIdentifier"), str):
            return app_id
        return ""
    return ""


class _Names(NamedTuple):
    shown: tuple[str, ...]  # on disk and in Finder: what the app is really called
    other: tuple[str, ...]  # what it calls itself, and its names in OTHER_NAMES


def names(bundle: Path) -> tuple[str, ...]:
    """All it is called: on disk, in the Dock, what it calls itself, and its other names. Visual Studio
    Code calls itself Code."""
    its = _names(bundle)
    return its.shown + its.other


def _names(bundle: Path) -> _Names:
    return _read_names(bundle, _version(bundle))


def _version(bundle: Path) -> tuple[object, ...]:
    """Changes when the app's Info.plist does, so that names are read once per installed version: asking for the
    name Finder shows takes 1 to 4 ms per app. Launch still reads the identity directly."""
    for info in (bundle / "Contents/Info.plist", bundle / "Info.plist"):
        try:
            stat = info.stat()
        except FileNotFoundError:
            continue
        except OSError:
            return ()
        return info, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
    return ()


@functools.lru_cache(maxsize=2048)
def _read_names(bundle: Path, version: tuple[object, ...]) -> _Names:
    from AppKit import NSBundle, NSFileManager

    def plain(found: Iterable[object]) -> dict[str, None]:
        return dict.fromkeys(str(n).removesuffix(".app") for n in found if n)

    shown = plain((bundle.stem, NSFileManager.defaultManager().displayNameAtPath_(str(bundle))))
    found = NSBundle.bundleWithPath_(str(bundle))
    own = [found.objectForInfoDictionaryKey_(key) if found else None
           for key in ("CFBundleDisplayName", "CFBundleName")]
    other = plain((*own, *OTHER_NAMES.get(bundle_id(bundle), ())))
    return _Names(tuple(shown), tuple(n for n in other if n not in shown))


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
