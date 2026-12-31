"""Offscreen QTest tests for Local model configuration and cancellable download in Settings."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from jumpseat import settings
from jumpseat.model import server
from jumpseat.model.server import DownloadCancelled, DownloadProgress
from jumpseat.types import Outcome
from jumpseat.ui.doctor import Check
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions


class FakeLocalActions:
    """In-memory SetupActions seam for testing Local mode without network or disk downloads."""

    def __init__(self, *, missing: dict[str, list[str]] | None = None, free_gb: float | None = 18.4):
        self.missing: dict[str, list[str]] = (
            missing
            if missing is not None
            else {
                "4b": [],
                "9b": ["Holo-3.1-9B.Q4_K_M.gguf", "Holo-3.1-9B.mmproj-f16.gguf"],
            }
        )
        self.free_gb = free_gb
        self.server_check = Check("Model server", True, "version: b13584")
        self.download_calls: list[str] = []
        self.download_gate: threading.Event | None = None
        self.download_started = threading.Event()
        self.download_error: str = ""
        self.actions = SetupActions(
            has_key=lambda host: False,
            save_key=lambda host, value: None,
            delete_key=lambda host: False,
            test_cloud=lambda cloud: Check("Model", True, "answers"),
            local_model_missing=lambda size: list(self.missing.get(size, [])),
            check_local_server=lambda: self.server_check,
            available_memory_gb=lambda: self.free_gb,
            download_local_model=self._download,
        )

    def _download(self, size: str, on_progress, cancel: threading.Event):
        self.download_calls.append(size)
        self.download_started.set()
        filename = f"Holo-3.1-{size.upper()}.Q4_K_M.gguf"
        if on_progress is not None:
            on_progress(DownloadProgress(filename, 1, 2, 25, 100))
        if self.download_gate is not None:
            while not self.download_gate.wait(0.02):
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled("Download cancelled.")
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Download cancelled.")
        if self.download_error:
            raise RuntimeError(self.download_error)
        if on_progress is not None:
            on_progress(DownloadProgress(filename, 1, 2, 100, 100))
            mmproj = f"Holo-3.1-{size.upper()}.mmproj-f16.gguf"
            on_progress(DownloadProgress(mmproj, 2, 2, 50, 50))
        self.missing[size] = []
        return f"/cache/{filename}", f"/cache/Holo-3.1-{size.upper()}.mmproj-f16.gguf"


@pytest.fixture
def make_window(app, config):
    windows: list[SettingsWindow] = []

    def create(actions: SetupActions, *, on_applied=None):
        win = SettingsWindow(actions, on_applied=on_applied)
        win.show()
        app.processEvents()
        windows.append(win)
        return win

    yield create
    for win in windows:
        win.close()


def test_settings_switches_between_cloud_and_local_with_readiness(config, make_window):
    fake = FakeLocalActions(free_gb=6.0)
    win = make_window(fake.actions)
    lf = win.local_form

    assert win.selected_use() == "cloud"
    assert not win.test_button.isHidden()
    assert not win.apply_button.isEnabled()

    # Toggle to Local (On this Mac).
    QTest.mouseClick(win.use_local_button, Qt.MouseButton.LeftButton)
    assert win.selected_use() == "local"
    assert win.test_button.isHidden()
    assert win.apply_button.isEnabled()  # dirty because use changed cloud -> local
    assert lf.selected_model() == "4b"
    assert "Downloaded" in lf.status_detail.text()
    assert "6.0 GB" in lf.status_detail.text()
    assert "Ready" == lf.status_badge.text()
    assert lf.download_button.isHidden()
    assert "Nothing leaves your Mac" in lf.privacy_note.text()

    # Switch to 9B: missing download + memory warning (6 GB < 8 GB needed).
    QTest.mouseClick(lf.card_9b, Qt.MouseButton.LeftButton)
    assert lf.selected_model() == "9b"
    assert "Not downloaded yet" in lf.status_detail.text()
    assert "8 GB" in lf.status_detail.text()
    assert not lf.download_button.isHidden()
    assert lf.download_button.text() == "Download & prepare"


def test_local_download_shows_progress_and_completes(config, until, make_window):
    fake = FakeLocalActions()
    fake.download_gate = threading.Event()
    win = make_window(fake.actions)
    lf = win.local_form

    QTest.mouseClick(win.use_local_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(lf.card_9b, Qt.MouseButton.LeftButton)
    assert not lf.download_button.isHidden()

    QTest.mouseClick(lf.download_button, Qt.MouseButton.LeftButton)
    assert fake.download_started.wait(2.0)
    until(lambda: not lf.progress_box.isHidden() and lf.progress_bar.value() == 25)
    assert not win.apply_button.isEnabled()  # disabled while download runs
    assert "Holo-3.1-9B" in lf.progress_label.text()

    fake.download_gate.set()
    until(lambda: lf.progress_box.isHidden() and not lf.is_downloading())
    assert fake.download_calls == ["9b"]
    assert lf.download_button.isHidden()
    assert lf.status_badge.text() == "Ready"
    assert "Downloaded" in lf.card_9b_status.text()
    assert win.apply_button.isEnabled()


def test_local_download_cancel_and_escape_abort_cleanly(config, until, make_window):
    fake = FakeLocalActions()
    fake.download_gate = threading.Event()
    win = make_window(fake.actions)
    lf = win.local_form

    QTest.mouseClick(win.use_local_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(lf.card_9b, Qt.MouseButton.LeftButton)

    # Cancel button aborts cleanly and keeps Download & prepare available.
    QTest.mouseClick(lf.download_button, Qt.MouseButton.LeftButton)
    assert fake.download_started.wait(2.0)
    until(lambda: not lf.progress_box.isHidden())
    QTest.mouseClick(lf.cancel_download_button, Qt.MouseButton.LeftButton)
    until(lambda: not lf.is_downloading() and lf.progress_box.isHidden())
    assert not lf.download_button.isHidden()
    assert "cancelled" in lf.download_message.text().lower()
    assert fake.missing["9b"]  # still missing

    # Escape cancels an active download too without closing Settings.
    fake.download_started.clear()
    QTest.mouseClick(lf.download_button, Qt.MouseButton.LeftButton)
    assert fake.download_started.wait(2.0)
    until(lambda: not lf.progress_box.isHidden())
    QTest.keyClick(win, Qt.Key.Key_Escape)
    until(lambda: not lf.is_downloading() and lf.progress_box.isHidden())
    assert win.isVisible()


def test_cancel_releases_the_controls_from_a_stuck_download_and_it_can_be_retried(
    config, until, make_window, stuck_hub
):
    def download(size, on_progress, cancel):
        return server.download_model_files(
            server.model_files(size), on_progress=on_progress, cancel=cancel
        )

    fake = FakeLocalActions()
    win = make_window(replace(fake.actions, download_local_model=download))
    lf = win.local_form
    files = server.PRESETS["9b"]
    QTest.mouseClick(win.use_local_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(lf.card_9b, Qt.MouseButton.LeftButton)

    QTest.mouseClick(lf.download_button, Qt.MouseButton.LeftButton)
    until(lambda: lf.progress_bar.value() > 0, seconds=20)
    QTest.mouseClick(lf.cancel_download_button, Qt.MouseButton.LeftButton)
    until(lambda: not lf.is_downloading())
    assert not stuck_hub.completed(files.model)
    assert lf.progress_box.isHidden() and not lf.download_button.isHidden()
    assert lf.card_4b.isEnabled() and lf.card_9b.isEnabled()
    assert lf.download_message.text() == "Download cancelled."

    (stuck_hub.folder / "finish").touch()
    QTest.mouseClick(lf.download_button, Qt.MouseButton.LeftButton)
    until(lambda: not lf.is_downloading(), seconds=20)
    assert stuck_hub.completed(files.model) and stuck_hub.completed(files.mmproj)
    assert lf.download_message.isHidden()


def test_local_apply_writes_toml_and_reloads_live_deferring_during_request(
    world, config, until, make_window
):
    reloaded = threading.Event()
    count = [0]

    def fake_start():
        count[0] += 1
        if count[0] >= 2:
            reloaded.set()
        return f"model-{count[0]}"

    world.server.start = fake_start
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem == "")
    assert count[0] == 1

    fake = FakeLocalActions()
    win = make_window(fake.actions, on_applied=world.controller.reload_model)
    QTest.mouseClick(win.use_local_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.local_form.card_9b, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    until(reloaded.is_set)
    parsed = settings.parse(config.read_text(encoding="utf-8"))
    assert parsed.use == "local"
    assert parsed.local == settings.Local(model="9b")
    assert not win.apply_button.isEnabled()

    # Switch back to 4b while a Request is running -> deferred until Request ends.
    running = threading.Event()
    release = threading.Event()

    def slow_script(desktop, on_event, confirm):
        running.set()
        release.wait(3.0)
        return Outcome("done", "Finished")

    world.script = slow_script
    world.controller.request("open Mail")
    until(running.is_set)

    QTest.mouseClick(win.local_form.card_4b, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    time.sleep(0.05)
    assert count[0] == 2
    assert world.controller.reload_pending is True

    release.set()
    until(lambda: count[0] == 3 and world.mode == "ready")
    assert settings.parse(config.read_text(encoding="utf-8")).local == settings.Local(model="4b")
    assert world.controller.reload_pending is False


def test_reloading_existing_local_config_selects_local_and_9b(config, make_window):
    config.parent.mkdir(parents=True)
    config.write_text('use = "local"\n[local]\nmodel = "9b"\n', encoding="utf-8")
    fake = FakeLocalActions()
    win = make_window(fake.actions)

    assert win.selected_use() == "local"
    assert win.local_form.selected_model() == "9b"
    assert not win.apply_button.isEnabled()


def test_disk_space_and_unknown_cache_status(make_window):
    from dataclasses import replace

    actions = replace(FakeLocalActions().actions, available_disk_gb=lambda: 2.5,
                      local_model_missing=None)
    win = make_window(actions)
    win.use_local_button.click()
    assert "2.5 GB disk space free" in win.local_form.status_detail.text()
    assert win.local_form.status_badge.text() == "Status unknown"


def test_external_server_changes_local_label(make_window, monkeypatch):
    monkeypatch.setenv("JUMPSEAT_SERVER_URL", "https://private.example")
    win = make_window(FakeLocalActions().actions)
    assert "External server" in win.use_local_button.text()
    assert "On this Mac" not in win.use_local_button.text()


def test_a_failed_status_check_is_shown_and_logged(config, make_window, caplog):
    private = "/private/sk-secret"

    def broken(*_):
        raise PermissionError(private)

    fake = FakeLocalActions()
    form = make_window(replace(fake.actions, local_model_missing=broken, available_memory_gb=broken)).local_form
    form.refresh_status()
    assert "Download status unavailable (PermissionError)" in form.status_detail.text()
    assert "Memory status unavailable (PermissionError)" in form.status_detail.text()
    assert "PermissionError" in caplog.text
    assert "sk-secret" not in caplog.text + form.status_detail.text()
