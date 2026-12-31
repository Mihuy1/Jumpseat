"""Apple Podcasts is Podcasts on disk. Real name lookup over pretend bundles; nothing is launched."""
from __future__ import annotations

import plistlib
import shutil
from types import SimpleNamespace

import pytest

pytest.importorskip("AppKit")

from fake import FakeDesktop, el, go_to, run, screen

from jumpseat.desktop import macos, macos_apps
from jumpseat.never import Never
from jumpseat.types import DesktopError, SeveralApps

APPLE = ("Podcasts", "com.apple.podcasts")
INSTANT, PLANNER = "Open Apple Podcasts.", "I want to hear a show"


@pytest.fixture(scope="module")
def bundles(tmp_path_factory):
    """A folder with pretend apps, one for each set. macOS takes 0.1 s to look at a new app, so tests share them."""
    made = {}

    def folder(apps):
        if apps not in made:
            made[apps] = tmp_path_factory.mktemp("apps")
            for name, app_id in apps:
                contents = made[apps] / f"{name}.app/Contents"
                contents.mkdir(parents=True)
                (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": app_id}))
        return made[apps]
    return folder


@pytest.fixture
def install(monkeypatch, bundles):
    """Installs pretend apps and returns a desktop that finds them the way the real one does."""
    monkeypatch.setattr(macos_apps, "SINGLE_APPS", ())
    monkeypatch.setattr(macos_apps, "running", list)
    monkeypatch.setattr(macos_apps, "default_browser", lambda: None)

    def make(*apps, now=None):
        real = SimpleNamespace(_app_folders=(bundles(apps),))
        front = screen(app="Podcasts", app_id=APPLE[1], window="Home")
        desktop = FakeDesktop(now or screen(app="Finder", app_id="com.apple.finder"), {("open", "Podcasts"): front})
        desktop.resolve_app = lambda name: macos.MacDesktop.resolve_app(real, name)
        return desktop
    return make


@pytest.mark.parametrize("request_text", [INSTANT, "Open Apple Podcasts app", "avaa apple podcasts", "open podcasts"])
def test_instant_action(install, request_text):
    r = run(install(APPLE), request=request_text)
    assert r.sent == [("open", "Podcasts")] and r.outcome.instant and not r.model.prompts


def test_planner(install):
    r = run(install(APPLE), go_to("Apple Podcasts"), request=PLANNER)
    assert ("open", "Podcasts") in r.sent and r.model.prompts


@pytest.mark.parametrize("name", ["Apple", "Apple Podcast", "Apple Podcasts Connect", "Google Podcasts", "Apple Notes"])
def test_nothing_else_gets_a_name(install, name):
    desktop = install(APPLE, ("Notes", "com.example.notes"))
    with pytest.raises(DesktopError):
        desktop.resolve_app(name)


def test_only_the_real_bundle_gets_the_name(install):
    desktop = install(("Podcasts", "com.example.podcasts"))
    with pytest.raises(DesktopError):
        desktop.resolve_app("Apple Podcasts")


def test_an_app_really_called_that_keeps_its_name(install):
    desktop = install(APPLE, ("Apple Podcasts", "com.example.player"))
    assert desktop.resolve_app("Apple Podcasts").app_id == "com.example.player"
    assert desktop.resolve_app("Podcasts").app_id == APPLE[1]


def test_a_name_that_differs_only_in_spaces_is_ambiguous(install):
    desktop = install(APPLE, ("ApplePodcasts", "com.example.player"))
    with pytest.raises(SeveralApps):
        desktop.resolve_app("Apple Podcasts")
    assert not run(desktop, request=INSTANT).sent


def test_split_words_are_not_an_instant_action(install):
    assert not run(install(APPLE), request="Open Apple Pod casts.").sent


def test_the_current_window_and_its_tabs_come_first(install):
    desktop = install(APPLE, now=screen(el(1, "button", "Apple Podcasts")))
    r = run(desktop, request=INSTANT)
    assert not r.sent and r.model.prompts
    tab = el(1, "tab", "Apple Podcasts", selected=False)
    for answers, request in (((), INSTANT), ((go_to("Apple Podcasts"),), PLANNER)):
        desktop.now, desktop.sent = screen(tab), []
        r = run(desktop, *answers, request=request)
        assert ("click", "Apple Podcasts") in r.sent and ("open", "Podcasts") not in r.sent


@pytest.mark.parametrize("entry", ["Podcasts", "Apple Podcasts", "com.apple.podcasts"])
@pytest.mark.parametrize("said", ["Podcasts", "Apple Podcasts"])
def test_blocked_under_every_name(install, entry, said):
    desktop = install(APPLE)
    for answers, request in (((), f"Open {said}."), ((go_to(said),), PLANNER)):
        r = run(desktop, *answers, request=request, never=Never(apps=(entry,)))
        assert not r.sent and r.outcome.status != "done"


def test_running_app_outside_scanned_folders(install, bundles, monkeypatch):
    install(APPLE)
    bundle = bundles((APPLE,)) / "Podcasts.app"
    monkeypatch.setattr(macos_apps, "running", lambda: [bundle])
    assert macos_apps.installed(())["Apple Podcasts"] == bundle


def test_replacing_bundle_removes_cached_alias(install, bundles, tmp_path):
    desktop = install(APPLE)
    shutil.copytree(bundles((APPLE,)) / "Podcasts.app", tmp_path / "Podcasts.app")
    desktop.resolve_app = lambda name: macos.MacDesktop.resolve_app(SimpleNamespace(_app_folders=(tmp_path,)), name)
    assert desktop.resolve_app("Apple Podcasts").app_id == APPLE[1]
    info = tmp_path / "Podcasts.app/Contents/Info.plist"
    info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.replacement"}))
    macos_apps._folder_entries.cache_clear()
    assert "Apple Podcasts" not in macos_apps.names(info.parent.parent)
    with pytest.raises(DesktopError):
        desktop.resolve_app("Apple Podcasts")
