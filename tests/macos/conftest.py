"""Live tests post real input, so they only run with `-m live` and only into windows they own."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
    "/Support/lsregister"
)


def pytest_configure(config):
    config.addinivalue_line("markers", "live: posts real input into a test app (macOS, opt in)")


def pytest_collection_modifyitems(config, items):
    if "live" in (config.option.markexpr or ""):
        return
    for item in items:
        if item.get_closest_marker("live"):
            item.add_marker(pytest.mark.skip(reason="live test, run with -m live"))


@pytest.fixture(autouse=True)
def no_waiting(pretend_time):
    """See `pretend_time`."""


@pytest.fixture
def world(monkeypatch):
    import fake_mac  # imports macOS modules

    return fake_mac.pretend(monkeypatch)


def screen_locked() -> bool:
    import Quartz

    session = Quartz.CGSessionCopyCurrentDictionary()
    return session is None or bool(session.get("CGSSessionScreenIsLocked"))


class Owner:
    """Whether the person whose Mac this is has left it alone. Our own events also reset the
    system's idle clock, so input no later than our last post does not count; during a run an
    event tap tells the two apart and any event that is not ours ends the run."""

    IDLE = 120

    def __init__(self) -> None:
        self.last_post = float("-inf")
        self.touched = self.tracking = False
        self.expecting_untagged = False  # while a test plays the part of the user

    def noticed(self, desktop) -> None:
        if not self.expecting_untagged:
            self.touched = True
            desktop.stop.stop("user input")

    def track_our_posts(self) -> None:
        import Quartz

        if self.tracking:
            return
        self.tracking = True
        post = Quartz.CGEventPost

        def tracked(tap, event):
            post(tap, event)
            self.last_post = time.monotonic()

        Quartz.CGEventPost = tracked

    def away(self) -> bool:
        import Quartz

        idle = Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType
        )
        return idle >= self.IDLE or time.monotonic() - idle <= self.last_post + 0.25


owner = Owner()


def require_quiet() -> None:
    if screen_locked():
        pytest.exit("NOT RUN: the screen is locked", returncode=3)
    if owner.touched or not owner.away():
        pytest.exit("NOT RUN: the owner is using the Mac", returncode=3)


class Guarded:
    """A MacDesktop that ends the whole run instead of acting when our window is not in front."""

    INPUT = ("click", "click_at", "set_text", "type_text", "key", "scroll", "move", "menu")

    def __init__(self, desktop, pid: int) -> None:
        self.desktop, self.pid = desktop, pid

    def __getattr__(self, name):
        if name in self.INPUT:
            self.check()
        return getattr(self.desktop, name)

    def check(self) -> None:
        from jumpseat.desktop import macos_ax

        require_quiet()
        if macos_ax.frontmost_pid() != self.pid:
            pytest.exit("the test window is not in front, stopping", returncode=3)

    def find(self, name: str, role: str = "", context: str = ""):
        seen = self.desktop.observe()
        found = [
            e for e in seen.elements
            if e.name == name and (not role or e.role == role) and context in e.context
        ]
        assert found, f"{role} {name!r} not in {[(e.role, e.name) for e in seen.elements]}"
        return found[0]


class TestApp:
    __test__ = False

    def __init__(self, state: Path) -> None:
        self.path = state
        self.owner = owner

    @property
    def state(self) -> dict:
        return json.loads(self.path.read_text())

    def wait(self, condition, seconds: float = 2) -> dict:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if condition(state := self.state):
                return state
            time.sleep(0.03)
        raise AssertionError(f"timed out; state is {self.state}")


def copy_python_app(folder: Path) -> None:
    """The app must not read anything under ~/Documents, where this checkout may be: macOS would
    ask the user for permission and block it until they answer."""
    shutil.copy(Path(__file__).with_name("testapp.py"), folder)
    for package in ("objc", "AppKit", "Foundation", "CoreFoundation", "PyObjCTools"):
        origin = Path(importlib.util.find_spec(package).submodule_search_locations[0])
        shutil.copytree(origin, folder / "site" / package)


@pytest.fixture(scope="module")
def testapp(tmp_path_factory):
    """The test app as a real bundle, so that starting it exercises `open` as well. A fresh one for
    each file, because the tests in a file build on the state they leave."""
    require_quiet()
    owner.track_our_posts()
    from jumpseat.desktop import macos_ax
    from jumpseat.desktop.macos import MacDesktop
    from jumpseat.types import StopToken

    folder = tmp_path_factory.mktemp("apps")
    state = folder / "state.json"
    bundle = folder / "Paperwork Testbed.app"
    (bundle / "Contents/MacOS").mkdir(parents=True)
    script = bundle / "Contents/MacOS/testbed"
    copy_python_app(folder)
    script.write_text(
        f'#!/bin/sh\nPYTHONPATH="{folder}/site" exec "{Path(sys._base_executable).resolve()}"'
        f' "{folder}/testapp.py" "{state}"\n'
    )
    script.chmod(0o755)
    (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "local.paperwork.testbed", "CFBundleName": "Paperwork Testbed",
        "CFBundleExecutable": "testbed", "CFBundlePackageType": "APPL",
        "NSHighResolutionCapable": True,
    }))
    desktop = MacDesktop(StopToken(), app_folders=[folder])
    app = TestApp(state)
    watcher = watch_owner(desktop)
    try:
        desktop.open("paperwork testbed")
        pid = app.wait(lambda s: s["ready"], 10)["pid"]
        assert macos_ax.frontmost_pid() == pid
        app.desktop = Guarded(desktop, pid)
        yield app
    finally:
        watcher.stop()
        desktop.close()
        if state.exists():
            pid = json.loads(state.read_text())["pid"]
            subprocess.run(["kill", "-CONT", str(pid)], check=False, capture_output=True)
            subprocess.run(["kill", str(pid)], check=False, capture_output=True)
        subprocess.run([LSREGISTER, "-u", str(bundle)], check=False, capture_output=True)
        shutil.rmtree(folder, ignore_errors=True)


def watch_owner(desktop):
    from jumpseat.desktop.hotkeys_macos import InputWatcher
    from jumpseat.desktop.macos_input import is_ours

    watcher = InputWatcher(lambda down: None, lambda what: None)
    # Stricter than the product: a single pixel of real mouse movement counts.
    watcher._interpreter.handle = lambda kind, event, now: (
        None if is_ours(event) else owner.noticed(desktop)
    )
    watcher.start()
    return watcher


@pytest.fixture(scope="session")
def start_guarded():
    """Context manager: starts a program of ours, waits until it is in front, closes it after."""
    from jumpseat.desktop import macos_ax
    from jumpseat.desktop.macos import MacDesktop
    from jumpseat.types import StopToken

    @contextlib.contextmanager
    def start(launch):
        require_quiet()
        owner.track_our_posts()
        desktop = MacDesktop(StopToken())
        watcher = watch_owner(desktop)
        process = launch()
        try:
            end = time.monotonic() + 15
            while macos_ax.frontmost_pid() != process.pid:
                if time.monotonic() > end:
                    pytest.fail("the program did not come to the front")
                time.sleep(0.1)
            yield Guarded(desktop, process.pid)
        finally:
            watcher.stop()
            desktop.close()
            process.terminate()
            process.wait(10)

    return start


@pytest.fixture
def app(testapp):
    """The running test app, with a fresh stop token that the owner's input would set."""
    from jumpseat.types import StopToken

    require_quiet()
    testapp.desktop.desktop.stop = StopToken()
    return testapp
