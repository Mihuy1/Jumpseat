"""Offscreen QTest tests for the Settings Blocked, Permissions, and System tabs."""
from __future__ import annotations

import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from jumpseat import app as jumpseat
from jumpseat import settings
from jumpseat.never import Never
from jumpseat.types import Outcome
from jumpseat.ui.blocked_tab import BlockedTab
from jumpseat.ui.doctor import Check, CheckState
from jumpseat.ui.permissions_tab import PermissionRow, PermissionsList, PermissionsTab
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions
from jumpseat.ui.system_tab import SystemTab


class FakeSystemActions:
    """In-memory SetupActions seam for Blocked, Permissions, and System tests."""

    def __init__(self, checks: list[Check] | None = None):
        self.checks: list[Check] = checks if checks is not None else [
            Check("Accessibility", True, "allowed"),
            Check("Screen recording", True, "allowed", required=False),
            Check("Microphone", True, "macOS will ask the first time you talk",
                  state=CheckState.WILL_ASK),
            Check("Speech", True, "downloaded", required=False, state=CheckState.DOWNLOADED),
            Check("Memory", True, "18.4 GB can be used now, about 1 GB needed", required=False,
                  free_gb=18.4),
        ]
        self.check_calls = 0
        self.check_error: Exception | None = None
        self.check_gate: threading.Event | None = None
        self.opened_panes: list[str] = []
        self.opened_configs: list[str] = []
        self.actions = SetupActions(
            has_key=lambda host: False,
            save_key=lambda host, value: None,
            delete_key=lambda host: False,
            test_cloud=lambda cloud: Check("Model", True, "answers"),
            check_system=self._check_system,
            open_system_settings=self._open_pane,
            open_config=self._open_config,
        )

    def _check_system(self) -> list[Check]:
        self.check_calls += 1
        if self.check_gate is not None:
            self.check_gate.wait(3.0)
        if self.check_error is not None:
            raise self.check_error
        return list(self.checks)

    def _open_pane(self, pane: str) -> None:
        self.opened_panes.append(pane)

    def _open_config(self, path) -> None:
        self.opened_configs.append(str(path))


@pytest.fixture
def make_window(app, config):
    windows: list[SettingsWindow] = []

    def create(
        actions: SetupActions,
        *,
        on_applied=None,
        on_never_changed=None,
        current_approve=None,
        approve_unsaved=None,
        on_approve_changed=None,
        on_run_setup=None,
    ) -> SettingsWindow:
        win = SettingsWindow(
            actions,
            on_applied=on_applied,
            on_never_changed=on_never_changed,
            current_approve=current_approve,
            approve_unsaved=approve_unsaved,
            on_approve_changed=on_approve_changed,
            on_run_setup=on_run_setup,
        )
        win.show()
        app.processEvents()
        windows.append(win)
        return win

    yield create
    for win in windows:
        win.close()


def test_toolbar_exposes_all_five_centered_tabs_and_switches_cleanly(app, make_window, until):
    fake = FakeSystemActions()
    win = make_window(fake.actions)

    assert list(win.tabs.keys()) == ["model", "speech", "blocked", "permissions", "system"]
    assert win.tabs["model"].text() == "Model"
    assert win.tabs["speech"].text() == "Speech"
    assert win.tabs["blocked"].text() == "Blocked"
    assert win.tabs["permissions"].text() == "Permissions"
    assert win.tabs["system"].text() == "System"
    assert win.current_tab() == "model"
    assert not win.footer.isHidden()

    # All toolbar tab buttons share an equal width and sit centered in the toolbar.
    widths = {btn.width() for btn in win.tabs.values()}
    assert len(widths) == 1
    left_edge = win.tabs["model"].geometry().left()
    right_edge = win.tabs["system"].geometry().right()
    toolbar_center = win.toolbar.rect().center().x()
    tabs_center = (left_edge + right_edge) / 2
    assert abs(tabs_center - toolbar_center) <= 2

    # Switch to Blocked tab via toolbar click.
    QTest.mouseClick(win.tabs["blocked"], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win.current_tab() == "blocked"
    assert win.tabs["blocked"].isChecked()
    assert win.footer.isHidden()
    assert win.stack.currentWidget() is win.blocked_tab

    # Switch to Permissions tab via toolbar click.
    QTest.mouseClick(win.tabs["permissions"], Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and win.permissions_tab.recheck_button.isEnabled())
    assert win.current_tab() == "permissions"
    assert win.tabs["permissions"].isChecked()
    assert win.footer.isHidden()
    assert win.stack.currentWidget() is win.permissions_tab

    # Switch to System tab via toolbar click.
    QTest.mouseClick(win.tabs["system"], Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 2 and win.system_tab.recheck_button.isEnabled())
    assert win.current_tab() == "system"
    assert win.tabs["system"].isChecked()
    assert win.footer.isHidden()
    assert win.stack.currentWidget() is win.system_tab

    # Switch back to Model tab.
    QTest.mouseClick(win.tabs["model"], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win.current_tab() == "model"
    assert not win.footer.isHidden()


def test_blocked_tab_shows_always_blocked_notice_and_existing_rules(config, make_window):
    config.parent.mkdir(parents=True)
    config.write_text(
        '[never]\n'
        'apps = ["Discord", "com.apple.MobileSMS"]\n'
        'sites = ["mybank.example"]\n'
        'tab_words = ["Netbank"]\n',
        encoding="utf-8",
    )
    fake = FakeSystemActions()
    win = make_window(fake.actions)
    QTest.mouseClick(win.tabs["blocked"], Qt.MouseButton.LeftButton)
    tab: BlockedTab = win.blocked_tab

    notice = tab.always_blocked_label.text()
    assert "Always blocked" in notice
    for phrase in (
        "Password managers",
        "Terminal",
        "permission pop-ups",
        "security settings",
        "password fields",
        "Approve nothing",
    ):
        assert phrase.lower() in notice.lower()

    # Always blocked callout has no remove button.
    assert not tab.always_blocked_box.findChildren(QPushButton)

    assert tab.values("apps") == ("Discord", "com.apple.MobileSMS")
    assert tab.values("sites") == ("mybank.example",)
    assert tab.values("tab_words") == ("Netbank",)
    assert "4 blocked rules" in tab.count_label.text()


def test_blocked_tab_validates_inline_and_does_not_save_invalid_entries(config, make_window):
    fake = FakeSystemActions()
    never_events = []
    win = make_window(fake.actions, on_never_changed=lambda: never_events.append(True))
    QTest.mouseClick(win.tabs["blocked"], Qt.MouseButton.LeftButton)
    tab: BlockedTab = win.blocked_tab

    # Empty app name.
    tab.inputs["apps"].setText("   ")
    QTest.mouseClick(tab.add_buttons["apps"], Qt.MouseButton.LeftButton)
    assert tab.errors["apps"].text()
    assert not tab.errors["apps"].isHidden()
    assert tab.values("apps") == ()
    assert not config.exists()

    # App path containing '/'.
    tab.inputs["apps"].setText("/Applications/Discord.app")
    QTest.mouseClick(tab.add_buttons["apps"], Qt.MouseButton.LeftButton)
    assert tab.errors["apps"].text()
    assert not tab.errors["apps"].isHidden()
    assert tab.values("apps") == ()
    assert not config.exists()

    # Invalid website domain.
    tab.inputs["sites"].setText("notadomain")
    QTest.mouseClick(tab.add_buttons["sites"], Qt.MouseButton.LeftButton)
    assert tab.errors["sites"].text()
    assert not tab.errors["sites"].isHidden()
    assert tab.values("sites") == ()
    assert not config.exists()

    # Empty and punctuation-only tab words.
    for bad in ("", "!!! ---"):
        tab.inputs["tab_words"].setText(bad)
        QTest.mouseClick(tab.add_buttons["tab_words"], Qt.MouseButton.LeftButton)
        assert tab.errors["tab_words"].text()
        assert not tab.errors["tab_words"].isHidden()
    assert tab.values("tab_words") == ()
    assert not config.exists()
    assert never_events == []


def test_blocked_tab_persists_add_remove_immediately_and_dedupes(config, make_window):
    fake = FakeSystemActions()
    changed_events: list[Never] = []
    win = make_window(fake.actions, on_never_changed=lambda: changed_events.append(True))
    QTest.mouseClick(win.tabs["blocked"], Qt.MouseButton.LeftButton)
    tab: BlockedTab = win.blocked_tab

    # Add an app using Return key.
    tab.inputs["apps"].setText("Messages")
    QTest.keyClick(tab.inputs["apps"], Qt.Key.Key_Return)
    assert tab.values("apps") == ("Messages",)
    assert tab.inputs["apps"].text() == ""
    assert tab.errors["apps"].isHidden()
    assert settings.parse(config.read_text(encoding="utf-8")).never.apps == ("Messages",)

    # Duplicate (case-insensitive) is rejected without creating a second pill.
    tab.inputs["apps"].setText("messages")
    QTest.mouseClick(tab.add_buttons["apps"], Qt.MouseButton.LeftButton)
    assert tab.values("apps") == ("Messages",)
    assert tab.errors["apps"].text()

    # Add a website and an extra tab word.
    tab.inputs["sites"].setText("https://www.mybank.example/login")
    QTest.mouseClick(tab.add_buttons["sites"], Qt.MouseButton.LeftButton)
    assert tab.values("sites") == ("https://www.mybank.example/login",)
    assert settings.parse(config.read_text(encoding="utf-8")).never.sites == (
        "https://www.mybank.example/login",
    )

    tab.inputs["tab_words"].setText("Netbank")
    QTest.mouseClick(tab.add_buttons["tab_words"], Qt.MouseButton.LeftButton)
    assert tab.values("tab_words") == ("Netbank",)
    assert "3 blocked rules" in tab.count_label.text()

    # Remove the app pill via its × button — persists immediately.
    remove_btn = tab.findChild(QPushButton, "remove:apps:Messages")
    assert remove_btn is not None
    QTest.mouseClick(remove_btn, Qt.MouseButton.LeftButton)
    assert tab.values("apps") == ()
    assert "2 blocked rules" in tab.count_label.text()
    parsed = settings.parse(config.read_text(encoding="utf-8"))
    assert parsed.never.apps == ()
    assert parsed.never.sites == ("https://www.mybank.example/login",)
    assert parsed.never.tab_words == ("Netbank",)
    assert len(changed_events) == 4


def test_blocked_tab_updates_chosen_model_live_without_restarting(config, monkeypatch, make_window):
    monkeypatch.setattr("jumpseat.model.key.read", lambda host: "k")
    config.parent.mkdir(parents=True)
    config.write_text('[never]\napps = ["Discord"]\n', encoding="utf-8")

    parts = jumpseat.real_parts()
    chosen = parts.server()
    chosen.start()
    start_calls = [0]
    original_start = chosen.start

    def counting_start():
        start_calls[0] += 1
        return original_start()

    chosen.start = counting_start
    assert parts.agent(None, None, None, None, "some").never.apps == ("Discord",)

    fake = FakeSystemActions()
    win = make_window(fake.actions, on_never_changed=chosen.reload_never)
    QTest.mouseClick(win.tabs["blocked"], Qt.MouseButton.LeftButton)
    tab: BlockedTab = win.blocked_tab

    # Adding a blocked site updates active rules live with zero model restarts.
    tab.inputs["sites"].setText("secretbank.example")
    QTest.mouseClick(tab.add_buttons["sites"], Qt.MouseButton.LeftButton)

    never = parts.agent(None, None, None, None, "some").never
    assert never.apps == ("Discord",)
    assert never.sites == ("secretbank.example",)
    assert start_calls[0] == 0

    # Removing updates live too.
    remove_btn = tab.findChild(QPushButton, "remove:apps:Discord")
    assert remove_btn is not None
    QTest.mouseClick(remove_btn, Qt.MouseButton.LeftButton)
    never = parts.agent(None, None, None, None, "some").never
    assert never.apps == ()
    assert never.sites == ("secretbank.example",)
    assert start_calls[0] == 0


def test_controller_reload_never_calls_server_without_restarting_model(world, until):
    calls = []
    world.server.reload_never = lambda: calls.append(True)
    world.controller.load()
    until(lambda: world.mode == "ready")
    started_before = world.server.started

    world.controller.reload_never()
    assert calls == [True]
    assert world.server.started == started_before


def test_blocked_tab_preserves_never_when_model_tab_applies(config, make_window):
    fake = FakeSystemActions()
    win = make_window(fake.actions)
    QTest.mouseClick(win.tabs["blocked"], Qt.MouseButton.LeftButton)
    win.blocked_tab.inputs["apps"].setText("Slack")
    QTest.mouseClick(win.blocked_tab.add_buttons["apps"], Qt.MouseButton.LeftButton)

    QTest.mouseClick(win.tabs["model"], Qt.MouseButton.LeftButton)
    form = win.model_form
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("high"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    parsed = settings.parse(config.read_text(encoding="utf-8"))
    assert parsed.cloud.thinking == "high"
    assert parsed.never.apps == ("Slack",)


def test_permissions_tab_renders_live_doctor_statuses_rechecks_and_launches_panes(
    config, until, make_window
):
    fake = FakeSystemActions(
        checks=[
            Check("Accessibility", False, "not allowed",
                  "Turn on Terminal in System Settings > Privacy & Security > Accessibility."),
            Check("Screen recording", False, "not allowed",
                  "Needed to find things apps don’t describe.", required=False),
            Check("Microphone", True, "macOS will ask the first time you talk",
                  state=CheckState.WILL_ASK),
            Check("Speech", False, "model not downloaded yet", required=False,
                  state=CheckState.NOT_DOWNLOADED),
            Check("Memory", True, "18.4 GB can be used now, about 1 GB needed", required=False,
                  free_gb=18.4),
        ]
    )
    fake.check_gate = threading.Event()
    win = make_window(fake.actions)
    tab: PermissionsTab = win.permissions_tab

    # Switching to Permissions triggers an async check.
    QTest.mouseClick(win.tabs["permissions"], Qt.MouseButton.LeftButton)
    assert not tab.recheck_button.isEnabled()
    assert "Checking" in tab.recheck_button.text()
    fake.check_gate.set()
    until(lambda: tab.recheck_button.isEnabled())

    assert list(tab.rows.keys()) == ["accessibility", "screen", "microphone"]
    assert tab.overall_badge.text() == "Needs attention"
    assert tab.rows["accessibility"].status_badge.text() == "Not allowed"
    assert tab.rows["screen"].status_badge.text() == "Not allowed"
    assert tab.rows["microphone"].status_badge.text() == "Will ask on first use"

    # Clicking Open System Settings buttons invokes the injected pane launcher.
    QTest.mouseClick(tab.rows["accessibility"].open_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(tab.rows["screen"].open_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(tab.rows["microphone"].open_button, Qt.MouseButton.LeftButton)
    assert fake.opened_panes == ["accessibility", "screen", "microphone"]

    # Re-check picks up updated statuses.
    fake.checks = [
        Check("Accessibility", True, "allowed"),
        Check("Screen recording", True, "allowed", required=False),
        Check("Microphone", True, "allowed", required=False),
        Check("Speech", True, "downloaded", required=False, state=CheckState.DOWNLOADED),
        Check("Memory", True, "16.2 GB can be used now, about 1 GB needed", required=False,
                  free_gb=16.2),
    ]
    QTest.mouseClick(tab.recheck_button, Qt.MouseButton.LeftButton)
    until(lambda: tab.recheck_button.isEnabled() and fake.check_calls == 2)
    assert tab.overall_badge.text() == "Ready"
    assert tab.rows["accessibility"].status_badge.text() == "Allowed"
    assert tab.rows["screen"].status_badge.text() == "Allowed"
    assert tab.rows["microphone"].status_badge.text() == "Allowed"


def test_system_tab_renders_live_doctor_statuses_rechecks_and_opens_config(
    config, until, make_window
):
    fake = FakeSystemActions(
        checks=[
            Check("Accessibility", True, "allowed"),
            Check("Screen recording", True, "allowed", required=False),
            Check("Microphone", True, "macOS will ask the first time you talk",
                  state=CheckState.WILL_ASK),
            Check("Speech", False, "model not downloaded yet", required=False,
                  state=CheckState.NOT_DOWNLOADED),
            Check("Memory", True, "18.4 GB can be used now, about 1 GB needed", required=False,
                  free_gb=18.4),
        ]
    )
    fake.check_gate = threading.Event()
    win = make_window(fake.actions)
    tab: SystemTab = win.system_tab

    # Switching to System triggers an async check.
    QTest.mouseClick(win.tabs["system"], Qt.MouseButton.LeftButton)
    assert not tab.recheck_button.isEnabled()
    assert "Checking" in tab.recheck_button.text()
    fake.check_gate.set()
    until(lambda: tab.recheck_button.isEnabled())

    assert list(tab.rows.keys()) == ["speech", "memory"]
    assert tab.overall_badge.text() == "Needs attention"
    assert tab.rows["speech"].status_badge.text() == "Not downloaded"
    assert "18.4 GB free" in tab.rows["memory"].status_badge.text()
    assert "About 1 GB needed for speech on this Mac." in tab.rows["memory"].hint_label.text()

    # Clicking Open config.toml invokes the injected config opener.
    QTest.mouseClick(tab.open_config_button, Qt.MouseButton.LeftButton)
    assert fake.opened_configs == [str(config)]

    # Re-check picks up updated statuses.
    fake.checks = [
        Check("Accessibility", True, "allowed"),
        Check("Screen recording", True, "allowed", required=False),
        Check("Microphone", True, "allowed", required=False),
        Check("Speech", True, "downloaded", required=False, state=CheckState.DOWNLOADED),
        Check("Memory", True, "16.2 GB can be used now, about 1 GB needed", required=False,
                  free_gb=16.2),
    ]
    QTest.mouseClick(tab.recheck_button, Qt.MouseButton.LeftButton)
    until(lambda: tab.recheck_button.isEnabled() and fake.check_calls == 2)
    assert tab.overall_badge.text() == "Ready"
    assert tab.rows["speech"].status_badge.text() == "Downloaded"
    assert "16.2 GB free" in tab.rows["memory"].status_badge.text()


def test_system_tab_memory_hint_includes_configured_speech_model(config, until, make_window):
    config.parent.mkdir(parents=True)
    config.write_text('use = "local"\n[speech]\nmodel = "cohere-transcribe-2.0"\n',
                      encoding="utf-8")
    fake = FakeSystemActions()
    win = make_window(fake.actions)
    QTest.mouseClick(win.tabs["system"], Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and win.system_tab.recheck_button.isEnabled())
    assert "local model" in win.system_tab.rows["memory"].hint_label.text().lower()
    assert "6.5 GB" in win.system_tab.rows["memory"].hint_label.text()
    assert "Cohere Transcribe 2.0" in win.system_tab.rows["speech"].hint_label.text()


def test_run_setup_again_hook_disabled_until_wired(app, make_window):
    fake = FakeSystemActions()
    win_unwired = make_window(fake.actions)
    assert not win_unwired.system_tab.run_setup_button.isEnabled()

    called = []
    win_wired = make_window(fake.actions, on_run_setup=lambda: called.append(True))
    QTest.mouseClick(win_wired.tabs["system"], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win_wired.system_tab.run_setup_button.isEnabled()
    QTest.mouseClick(win_wired.system_tab.run_setup_button, Qt.MouseButton.LeftButton)
    assert called == [True]


def test_reusable_permissions_list_for_onboarding(app):
    opened = []
    widget = PermissionsList(on_open_pane=opened.append)
    assert list(widget.rows.keys()) == ["accessibility", "screen", "microphone"]
    widget.update_from_checks([
        Check("Accessibility", True, "allowed"),
        Check("Screen recording", False, "not allowed", required=False),
        Check("Microphone", True, "macOS will ask the first time you talk",
                  state=CheckState.WILL_ASK),
    ])
    assert widget.rows["accessibility"].status_badge.text() == "Allowed"
    assert widget.rows["screen"].status_badge.text() == "Not allowed"
    assert widget.rows["microphone"].status_badge.text() == "Will ask on first use"
    QTest.mouseClick(widget.rows["screen"].open_button, Qt.MouseButton.LeftButton)
    assert opened == ["screen"]
    widget.close()


def test_doctor_check_system_skips_cloud_call_and_scales_memory_threshold(monkeypatch, config):
    from jumpseat.ui import doctor

    monkeypatch.setattr(doctor, "check_permissions",
                        lambda: [Check("Accessibility", True, "allowed")])
    monkeypatch.setattr(doctor, "check_speech", lambda _speech: Check("Speech", True, "downloaded"))
    monkeypatch.setattr(doctor, "available_gb", lambda: 3.0)
    monkeypatch.setattr(
        doctor,
        "check_cloud",
        lambda *_args: (_ for _ in ()).throw(AssertionError("cloud must not be called")),
    )

    cloud_checks = doctor.check_system("cloud")
    assert [c.name for c in cloud_checks] == ["Accessibility", "Speech", "Memory"]
    assert cloud_checks[-1].ok is True
    assert "1 GB needed" in cloud_checks[-1].detail

    local_checks = doctor.check_system("local")
    assert [c.name for c in local_checks] == ["Accessibility", "Speech", "Memory"]
    assert local_checks[-1].ok is False
    assert "5 GB needed" in local_checks[-1].detail


def test_invalid_config_cannot_erase_blocked_rules(make_window, config):
    config.parent.mkdir()
    original = '[never]\napps = ["Private"]\n[local]\nmodel = "bad"\n'
    config.write_text(original)
    win = make_window(FakeSystemActions().actions)
    win.blocked_tab.inputs["apps"].setText("Mail")
    win.blocked_tab.add_buttons["apps"].click()
    assert "Line 4" in win.blocked_tab.errors["apps"].text()
    win.use_local_button.click()
    assert not win.apply()
    assert config.read_text() == original


def test_pasted_website_secrets_removed_and_external_model_preserved(make_window, config):
    win = make_window(FakeSystemActions().actions)
    settings.save(settings.Settings(use="local", local=settings.Local("9b")))
    win.blocked_tab.inputs["sites"].setText("https://a:secret@bank.example/login?token=secret")
    win.blocked_tab.add_buttons["sites"].click()
    assert "secret" not in config.read_text()
    assert settings.load().never.sites == ("bank.example",)
    assert settings.load().local.model == "9b"
    assert settings.load().use == "local"


def test_rechecking_after_model_switch_updates_memory_hint(make_window, until):
    fake = FakeSystemActions()
    win = make_window(fake.actions)
    win.select_tab("system")
    until(lambda: win.system_tab.has_checked)
    win.select_tab("model")
    win.use_local_button.click()
    win.local_form.card_9b.click()
    win.apply_button.click()
    win.select_tab("system")
    until(lambda: fake.check_calls == 2 and win.system_tab.has_checked)
    assert "8 GB" in win.system_tab.rows["memory"].hint_label.text()


def test_permissions_tab_approval_mode_persists_and_syncs_live(config, make_window):
    fake = FakeSystemActions()
    changed: list[str] = []
    win = make_window(fake.actions, on_approve_changed=changed.append)
    tab: PermissionsTab = win.permissions_tab

    # Defaults to Approve some.
    assert tab.approve_mode() == "some"
    assert tab.approval_radios["some"].isChecked()
    assert not tab.approval_radios["nothing"].isChecked()

    # Switching to Approve nothing persists immediately to config.toml and notifies caller.
    QTest.mouseClick(win.tabs["permissions"], Qt.MouseButton.LeftButton)
    tab.approval_radios["nothing"].click()
    assert tab.approve_mode() == "nothing"
    assert tab.approval_radios["nothing"].isChecked()
    assert changed == ["nothing"]
    assert settings.parse(config.read_text(encoding="utf-8")).approve == "nothing"

    # Applying Model tab settings preserves the saved approval mode.
    QTest.mouseClick(win.tabs["model"], Qt.MouseButton.LeftButton)
    form = win.model_form
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("high"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    assert settings.parse(config.read_text(encoding="utf-8")).approve == "nothing"

    # External sync (e.g. menu bar switch) updates the radio selection without firing callback.
    win.sync_approve("some")
    assert tab.approve_mode() == "some"
    assert tab.approval_radios["some"].isChecked()
    assert changed == ["nothing"]

    # Reopening Settings loads the persisted mode from config.toml.
    win2 = make_window(fake.actions)
    assert win2.permissions_tab.approve_mode() == "nothing"
    assert win2.permissions_tab.approval_radios["nothing"].isChecked()


def test_invalid_config_cannot_be_overwritten_by_approval_mode(make_window, config):
    config.parent.mkdir()
    original = 'approve = "some"\n[local]\nmodel = "bad"\n'
    config.write_text(original, encoding="utf-8")
    win = make_window(FakeSystemActions().actions)
    tab: PermissionsTab = win.permissions_tab

    tab.approval_radios["nothing"].click()
    assert tab.approve_mode() == "some"
    assert tab.approval_radios["some"].isChecked()
    assert "Line 3" in tab.approval_error.text()
    assert not tab.approval_error.isHidden()
    assert config.read_text(encoding="utf-8") == original


def test_settings_keeps_controller_approve_on_invalid_config_and_syncs_hand_edits(
    config, make_window
):
    live_mode = ["nothing"]
    win = make_window(
        FakeSystemActions().actions,
        current_approve=lambda: live_mode[0],
        on_approve_changed=lambda mode: live_mode.__setitem__(0, mode),
    )

    # Corrupt config.toml while controller is on "nothing": Settings must keep showing "nothing".
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('[local]\nmodel = "bad"\n', encoding="utf-8")
    win.reload_from_disk()
    assert win.permissions_tab.approve_mode() == "nothing"
    assert win.permissions_tab.approval_radios["nothing"].isChecked()

    # Clicking "Approve some" attempts to save and surfaces the inline error (not a silent no-op).
    win.permissions_tab.approval_radios["some"].click()
    assert win.permissions_tab.approve_mode() == "nothing"
    assert not win.permissions_tab.approval_error.isHidden()

    # Fixing and hand-editing config.toml to "some" syncs both Settings and controller on reload.
    config.write_text('approve = "some"\n', encoding="utf-8")
    win.reload_from_disk()
    assert live_mode[0] == "some"
    assert win.permissions_tab.approve_mode() == "some"
    assert win.permissions_tab.approval_radios["some"].isChecked()


def test_permissions_tab_rechecks_when_settings_reopens(app, until, make_window):
    fake = FakeSystemActions(
        checks=[
            Check("Accessibility", False, "not allowed"),
            Check("Screen recording", True, "allowed", required=False),
            Check("Microphone", True, "allowed", required=False),
        ]
    )
    win = make_window(fake.actions)
    QTest.mouseClick(win.tabs["permissions"], Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and win.permissions_tab.recheck_button.isEnabled())
    assert win.permissions_tab.rows["accessibility"].status_badge.text() == "Not allowed"

    # Grant Accessibility while Settings is closed, then reopen via present().
    win.close()
    app.processEvents()
    fake.checks = [
        Check("Accessibility", True, "allowed"),
        Check("Screen recording", True, "allowed", required=False),
        Check("Microphone", True, "allowed", required=False),
    ]
    win.present()
    until(lambda: fake.check_calls == 2 and win.permissions_tab.recheck_button.isEnabled())
    assert win.permissions_tab.rows["accessibility"].status_badge.text() == "Allowed"


def test_menu_failed_approve_save_still_switches_live_and_reports_error(ready):
    errors: list[str] = []
    ready.controller._save_approve = lambda _mode: "Line 2: invalid config"
    ready.controller.approval_save_failed.connect(errors.append)

    ready.controller.switch_approval()
    assert ready.controller.approve == "nothing"
    assert errors == ["Line 2: invalid config"]
    assert ready.controller.state.title == "Approval mode not saved"
    assert "Line 2: invalid config" in ready.controller.state.detail


def test_settings_approve_change_does_not_cut_pause_short(ready, until):
    let_go = threading.Event()
    ready.script = lambda *_: let_go.wait(5) and Outcome("done", "")
    ready.controller.request("open Safari")
    until(lambda: ready.goals == ["open Safari"])  # it runs, so the agent is there
    ready.now += 1
    ready.controller._on_takeover("mouse")
    assert ready.desktop.stop.paused

    ready.controller.set_approval("nothing", persist=False)
    assert ready.controller.approve == "nothing"
    assert ready.agent.mode == "nothing"
    # Pause was NOT cut short by a Settings change.
    assert ready.desktop.stop.paused
    ready.controller.stop("done")
    let_go.set()
    until(lambda: not ready.controller.state.running)


def test_controller_picks_up_saved_approve_after_try_again(world, until):
    disk_mode = [None]
    world.controller._read_approve = lambda: disk_mode[0]
    world.controller._approve_loaded = False
    world.controller.approve = "some"

    # File is fixed before Try again -> controller loads saved "nothing".
    disk_mode[0] = "nothing"
    world.controller.load()
    until(lambda: world.mode == "ready")
    assert world.controller.approve == "nothing"


def test_failed_menu_save_is_not_reverted_when_opening_settings(config, world, make_window):
    # Start with saved "nothing" on disk and controller on "nothing".
    settings.save(settings.Settings(approve="nothing"))
    world.controller.approve = "nothing"
    world.controller._save_approve = lambda _mode: "Read-only config"

    # Switching to "some" in the menu fails to save, but keeps "some" live and marks unsaved.
    world.controller.switch_approval()
    assert world.controller.approve == "some"
    assert world.controller.approve_unsaved is True

    # Opening Settings while disk still says "nothing" must NOT revert controller to "nothing".
    win = make_window(
        FakeSystemActions().actions,
        current_approve=lambda: world.controller.approve,
        approve_unsaved=lambda: world.controller.approve_unsaved,
        on_approve_changed=lambda mode: world.controller.set_approval(mode, persist=False),
    )
    assert world.controller.approve == "some"
    assert win.permissions_tab.approve_mode() == "some"
    assert win.permissions_tab.approval_radios["some"].isChecked()

    # Even if the file was invalid and later fixed (still containing "nothing"), reopening
    # Settings keeps the user's session choice ("some") instead of silently turning "nothing" on.
    win.reload_from_disk()
    assert world.controller.approve == "some"
    assert win.permissions_tab.approve_mode() == "some"

    # Applying from Model tab persists the user's live choice ("some") and clears approve_unsaved.
    form = win.model_form
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("high"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    assert world.controller.approve == "some"
    assert world.controller.approve_unsaved is False
    assert settings.parse(config.read_text(encoding="utf-8")).approve == "some"


def test_menu_save_error_does_not_clobber_loading_or_listening_states(world, until):
    from jumpseat.ui import state as states
    from jumpseat.ui.state import Mode

    world.controller._save_approve = lambda _mode: "Read-only config"
    world.controller._show(states.show(world.controller.state, Mode.LOADING, "Starting"))
    world.controller.switch_approval()
    assert world.controller.approve == "nothing"
    assert world.controller.state.mode is Mode.LOADING
    assert world.controller._pending_approve_error == "Read-only config"

    # Once loading completes and enters idle, the deferred notice is shown.
    world.controller.load()
    until(lambda: world.controller.state.title == "Approval mode not saved")
    assert "Read-only config" in world.controller.state.detail
    assert world.controller._pending_approve_error == ""


def test_permissions_tab_shows_a_failed_check_logs_it_and_checks_again(
    app, until, make_window, caplog
):
    fake = FakeSystemActions()
    win = make_window(fake.actions)
    tab: PermissionsTab = win.permissions_tab
    QTest.mouseClick(win.tabs["permissions"], Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and tab.recheck_button.isEnabled())

    fake.check_error = RuntimeError("Accessibility is not answering\nsecond line")
    tab.recheck_button.click()
    until(lambda: fake.check_calls == 2 and tab.recheck_button.isEnabled())
    assert tab.status_label.text() == "Couldn’t check: Accessibility is not answering"
    assert tab.overall_badge.text() == "Check failed"
    # What the check before this one found is not left standing.
    assert {row.status_badge.text() for row in tab.rows.values()} == {"Unknown"}
    [record] = [r for r in caplog.records if r.name.startswith("jumpseat.")]
    assert record.levelname == "ERROR" and "second line" in str(record.exc_info[1])

    fake.check_error = None
    tab.recheck_button.click()
    until(lambda: fake.check_calls == 3 and tab.recheck_button.isEnabled())
    assert tab.overall_badge.text() == "Ready"
    assert tab.status_label.text() == "Everything needed is in place."
    assert tab.rows["accessibility"].status_badge.text() == "Allowed"


@pytest.mark.parametrize(("name", "check", "badge"), [
    ("microphone", Check("Microphone", True, "reworded", state=CheckState.WILL_ASK),
     "Will ask on first use"),
    ("microphone", Check("Microphone", True, "it will ask"), "Allowed"),
    ("speech", Check("Speech model", True, "reworded", state=CheckState.DOWNLOADED), "Downloaded"),
    ("speech", Check("Speech model", True, "never downloaded"), "Configured"),
    ("speech", Check("Speech model", False, "reworded", state=CheckState.NOT_DOWNLOADED),
     "Not downloaded"),
    ("speech", Check("Speech model", False, "not downloaded"), "Unavailable"),
    ("memory", Check("Memory", True, "about 5 GB needed", free_gb=12.34), "12.3 GB free"),
    ("memory", Check("Memory", True, "reworded", state=CheckState.UNKNOWN), "Unknown"),
])
def test_a_badge_goes_by_the_state_of_a_check_not_its_words(app, name, check, badge):
    row = PermissionRow(name, "Title", "Hint")
    row.apply_check(check)
    assert row.status_badge.text() == badge
