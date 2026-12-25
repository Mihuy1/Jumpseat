"""Offscreen QTest tests for the Settings Blocked and Permissions & System tabs."""
from __future__ import annotations

import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from openskydive import app as openskydive
from openskydive import settings
from openskydive.never import Never
from openskydive.ui.blocked_tab import BlockedTab
from openskydive.ui.doctor import Check
from openskydive.ui.permissions_tab import PermissionsList, PermissionsSystemTab
from openskydive.ui.settings_window import SettingsWindow
from openskydive.ui.setup_actions import SetupActions


class FakeSystemActions:
    """In-memory SetupActions seam for Blocked and Permissions & System tests."""

    def __init__(self, checks: list[Check] | None = None):
        self.checks: list[Check] = checks if checks is not None else [
            Check("Accessibility", True, "allowed"),
            Check("Screen recording", True, "allowed", required=False),
            Check("Microphone", True, "macOS will ask the first time you talk"),
            Check("Speech", True, "downloaded", required=False),
            Check("Memory", True, "18.4 GB can be used now, about 1 GB needed", required=False),
        ]
        self.check_calls = 0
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
        on_run_setup=None,
    ) -> SettingsWindow:
        win = SettingsWindow(
            actions,
            on_applied=on_applied,
            on_never_changed=on_never_changed,
            on_run_setup=on_run_setup,
        )
        win.show()
        app.processEvents()
        windows.append(win)
        return win

    yield create
    for win in windows:
        win.close()


def test_toolbar_exposes_all_three_tabs_and_switches_cleanly(app, make_window, until):
    fake = FakeSystemActions()
    win = make_window(fake.actions)

    assert list(win.tabs.keys()) == ["model", "blocked", "system"]
    assert win.tabs["model"].text() == "Model"
    assert win.tabs["blocked"].text() == "Blocked"
    assert win.tabs["system"].text().replace("&&", "&") == "Permissions & System"
    assert win.current_tab() == "model"
    assert not win.footer.isHidden()

    # Switch to Blocked tab via toolbar click.
    QTest.mouseClick(win.tabs["blocked"], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win.current_tab() == "blocked"
    assert win.tabs["blocked"].isChecked()
    assert win.footer.isHidden()
    assert win.stack.currentWidget() is win.blocked_tab

    # Switch to Permissions & System tab via toolbar click.
    QTest.mouseClick(win.tabs["system"], Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and win.permissions_tab.recheck_button.isEnabled())
    assert win.current_tab() == "system"
    assert win.tabs["system"].isChecked()
    assert win.footer.isHidden()
    assert win.stack.currentWidget() is win.permissions_tab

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
    monkeypatch.setattr("openskydive.model.key.read", lambda host: "k")
    config.parent.mkdir(parents=True)
    config.write_text('[never]\napps = ["Discord"]\n', encoding="utf-8")

    parts = openskydive.real_parts()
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
            Check("Microphone", True, "macOS will ask the first time you talk"),
            Check("Speech", False, "model not downloaded yet", required=False),
            Check("Memory", True, "18.4 GB can be used now, about 1 GB needed", required=False),
        ]
    )
    fake.check_gate = threading.Event()
    win = make_window(fake.actions)
    tab: PermissionsSystemTab = win.permissions_tab

    # Switching to Permissions & System triggers an async check.
    QTest.mouseClick(win.tabs["system"], Qt.MouseButton.LeftButton)
    assert not tab.recheck_button.isEnabled()
    assert "Checking" in tab.recheck_button.text()
    fake.check_gate.set()
    until(lambda: tab.recheck_button.isEnabled())

    assert tab.overall_badge.text() == "Needs attention"
    assert tab.rows["accessibility"].status_badge.text() == "Not allowed"
    assert tab.rows["screen"].status_badge.text() == "Not allowed"
    assert tab.rows["microphone"].status_badge.text() == "Will ask on first use"
    assert tab.rows["speech"].status_badge.text() == "Not downloaded"
    assert "18.4 GB free" in tab.rows["memory"].status_badge.text()
    assert "Cloud mode" in tab.rows["memory"].hint_label.text()

    # Clicking Open System Settings buttons invokes the injected pane launcher.
    QTest.mouseClick(tab.rows["accessibility"].open_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(tab.rows["screen"].open_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(tab.rows["microphone"].open_button, Qt.MouseButton.LeftButton)
    assert fake.opened_panes == ["accessibility", "screen", "microphone"]

    # Clicking Open config.toml invokes the injected config opener.
    QTest.mouseClick(tab.open_config_button, Qt.MouseButton.LeftButton)
    assert fake.opened_configs == [str(config)]

    # Re-check picks up updated statuses.
    fake.checks = [
        Check("Accessibility", True, "allowed"),
        Check("Screen recording", True, "allowed", required=False),
        Check("Microphone", True, "allowed", required=False),
        Check("Speech", True, "downloaded", required=False),
        Check("Memory", True, "16.2 GB can be used now, about 1 GB needed", required=False),
    ]
    QTest.mouseClick(tab.recheck_button, Qt.MouseButton.LeftButton)
    until(lambda: tab.recheck_button.isEnabled() and fake.check_calls == 2)
    assert tab.overall_badge.text() == "Ready"
    assert tab.rows["accessibility"].status_badge.text() == "Allowed"
    assert tab.rows["screen"].status_badge.text() == "Allowed"
    assert tab.rows["microphone"].status_badge.text() == "Allowed"
    assert tab.rows["speech"].status_badge.text() == "Downloaded"
    assert "16.2 GB free" in tab.rows["memory"].status_badge.text()


def test_permissions_tab_memory_hint_reflects_local_mode(config, until, make_window):
    config.parent.mkdir(parents=True)
    config.write_text('use = "local"\n', encoding="utf-8")
    fake = FakeSystemActions()
    win = make_window(fake.actions)
    QTest.mouseClick(win.tabs["system"], Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and win.permissions_tab.recheck_button.isEnabled())
    assert "local model" in win.permissions_tab.rows["memory"].hint_label.text().lower()
    assert "5 GB" in win.permissions_tab.rows["memory"].hint_label.text()


def test_run_setup_again_hook_disabled_until_wired(app, make_window):
    fake = FakeSystemActions()
    win_unwired = make_window(fake.actions)
    assert not win_unwired.permissions_tab.run_setup_button.isEnabled()

    called = []
    win_wired = make_window(fake.actions, on_run_setup=lambda: called.append(True))
    QTest.mouseClick(win_wired.tabs["system"], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win_wired.permissions_tab.run_setup_button.isEnabled()
    QTest.mouseClick(win_wired.permissions_tab.run_setup_button, Qt.MouseButton.LeftButton)
    assert called == [True]


def test_reusable_permissions_list_for_onboarding(app):
    opened = []
    widget = PermissionsList(on_open_pane=opened.append)
    assert list(widget.rows.keys()) == ["accessibility", "screen", "microphone"]
    widget.update_from_checks([
        Check("Accessibility", True, "allowed"),
        Check("Screen recording", False, "not allowed", required=False),
        Check("Microphone", True, "macOS will ask the first time you talk"),
    ])
    assert widget.rows["accessibility"].status_badge.text() == "Allowed"
    assert widget.rows["screen"].status_badge.text() == "Not allowed"
    assert widget.rows["microphone"].status_badge.text() == "Will ask on first use"
    QTest.mouseClick(widget.rows["screen"].open_button, Qt.MouseButton.LeftButton)
    assert opened == ["screen"]
    widget.close()


def test_doctor_check_system_skips_cloud_call_and_scales_memory_threshold(monkeypatch, config):
    from openskydive.ui import doctor

    monkeypatch.setattr(doctor, "check_permissions",
                        lambda: [Check("Accessibility", True, "allowed")])
    monkeypatch.setattr(doctor, "check_speech", lambda: Check("Speech", True, "downloaded"))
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
    until(lambda: win.permissions_tab.has_checked)
    win.select_tab("model")
    win.use_local_button.click()
    win.local_form.card_9b.click()
    win.apply_button.click()
    win.select_tab("system")
    until(lambda: fake.check_calls == 2 and win.permissions_tab.has_checked)
    assert "8 GB" in win.permissions_tab.rows["memory"].hint_label.text()
