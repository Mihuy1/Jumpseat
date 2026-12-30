"""Offscreen QTest tests for the Settings window, CloudModelForm, Menu, and Panel recovery."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QKeySequence, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit

from jumpseat import settings
from jumpseat.model import key
from jumpseat.types import Outcome
from jumpseat.ui import state as s
from jumpseat.ui.cloud_form import OTHER_MODEL
from jumpseat.ui.doctor import Check
from jumpseat.ui.menu import Menu
from jumpseat.ui.panel import Panel
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions


class FakeActions:
    """In-memory SetupActions seam for testing UI flows without network or OS side effects."""

    def __init__(self, *, use_keychain: bool = False):
        self.keys: dict[str, str] = {}
        self.test_calls: list[settings.Cloud] = []
        self.test_result = Check("Model", True, "answers")
        self.test_gate: threading.Event | None = None
        if use_keychain:
            self.actions = SetupActions(
                has_key=key.has,
                save_key=key.store,
                delete_key=key.delete,
                test_cloud=self._test_cloud,
            )
        else:
            self.actions = SetupActions(
                has_key=lambda host: host in self.keys,
                save_key=self._save_key,
                delete_key=lambda host: self.keys.pop(host, None) is not None,
                test_cloud=self._test_cloud,
            )

    def _save_key(self, host: str, value: str) -> None:
        from jumpseat.model.client import ModelError

        if not key.usable(value):
            raise ModelError("This is not a key.")
        self.keys[host] = value

    def _test_cloud(self, cloud: settings.Cloud) -> Check:
        self.test_calls.append(cloud)
        if self.test_gate is not None:
            self.test_gate.wait(3.0)
        return self.test_result


@pytest.fixture
def make_window(app, config):
    windows: list[SettingsWindow] = []

    def create(actions: SetupActions, *, on_applied=None, reload_target=None, on_memory_changed=None):
        win = SettingsWindow(
            actions,
            on_applied=on_applied or reload_target,
            on_memory_changed=on_memory_changed,
        )
        win.show()
        app.processEvents()
        windows.append(win)
        return win

    yield create
    for win in windows:
        win.close()


def test_menu_settings_action_has_cmd_comma_and_opens_settings(world, app):
    opened = []
    menu = Menu(world.controller, lambda: None, open_settings=lambda: opened.append(True))
    assert menu.settings.text() == "Settings…"
    assert menu.settings.shortcut() == QKeySequence(QKeySequence.StandardKey.Preferences)
    menu.settings.trigger()
    assert opened == [True]


def test_toolbar_tabs_theme_and_cmd_w_keeps_panel_non_activating(app, make_window):
    fake = FakeActions()
    win = make_window(fake.actions)
    panel = Panel()
    panel.render_state(s.started(s.ready(s.PanelState()), "check mail"))
    flag = Qt.WindowType.WindowDoesNotAcceptFocus
    assert panel.windowHandle().flags() & flag

    # Top toolbar tab bar has Model selected.
    assert "model" in win.tabs
    assert win.tabs["model"].isChecked()
    assert win.current_tab() == "model"

    # Restyling for Light/Dark keeps widgets valid.
    win.restyle()

    # Closing via Cmd+W (Close shortcut) hides Settings and leaves Panel non-activating.
    QTest.keyClick(win, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert not win.isVisible()
    assert panel.windowHandle().flags() & flag
    panel.close()


def test_switching_four_named_services_updates_defaults_and_tier_visibility(make_window):
    fake = FakeActions()
    win = make_window(fake.actions)
    form = win.model_form

    assert [form.service_combo.itemData(i) for i in range(form.service_combo.count())] == [
        "gemini", "openai", "openrouter", "cerebras", None, "custom"
    ]
    assert form.service_combo.currentData() == "gemini"
    assert not form.tier_row.isHidden()
    assert form.draft_cloud().model == "gemini-3.5-flash-lite"
    assert not win.apply_button.isEnabled()  # clean against defaults

    # Switch to OpenAI: Fast mode toggle is shown (off by default), model/thinking switch to OpenAI defaults.
    idx = form.service_combo.findData("openai")
    form.service_combo.setCurrentIndex(idx)
    assert not form.tier_row.isHidden()
    assert form.tier_title.text() == "Fast mode"
    assert form.standard_tier_button.text() == "Off"
    assert form.priority_tier_button.text() == "On"
    assert form.standard_tier_button.accessibleName() == "Fast mode off"
    assert form.priority_tier_button.accessibleName() == "Fast mode on"
    assert form.standard_tier_button.isChecked()
    assert form.draft_cloud().tier == ""
    assert form.draft_cloud().address == "https://api.openai.com/v1"
    assert form.draft_cloud().model == "gpt-6-luna"
    assert form.draft_cloud().thinking == "low"
    assert win.apply_button.isEnabled()

    # OpenRouter
    form.service_combo.setCurrentIndex(form.service_combo.findData("openrouter"))
    assert form.tier_row.isHidden()
    assert form.draft_cloud().address == "https://openrouter.ai/api/v1"
    assert form.draft_cloud().model == "google/gemini-3.5-flash-lite"

    # Cerebras
    form.service_combo.setCurrentIndex(form.service_combo.findData("cerebras"))
    assert form.tier_row.isHidden()
    assert form.draft_cloud().address == "https://api.cerebras.ai/v1"
    assert form.draft_cloud().model == "qwen-3.8-27b"

    # Back to Gemini: Speed tier returns with Gemini labels.
    form.service_combo.setCurrentIndex(form.service_combo.findData("gemini"))
    assert not form.tier_row.isHidden()
    assert form.tier_title.text() == "Speed tier"
    assert form.standard_tier_button.text() == "Standard"
    assert form.priority_tier_button.text() == "Priority"
    assert form.standard_tier_button.accessibleName() == "Speed tier standard"
    assert form.priority_tier_button.accessibleName() == "Speed tier priority"
    assert not win.apply_button.isEnabled()  # back to baseline values


def test_keychain_add_cancel_esc_replace_and_remove_per_host(keychain, config, app, make_window):
    fake = FakeActions(use_keychain=True)
    win = make_window(fake.actions)
    form = win.model_form
    host = "generativelanguage.googleapis.com"
    secret = "AIza-first-secret-key"
    replacement = "AIza-second-secret-key"

    assert "No key saved" in form.key_status.text()
    assert host in form.key_status.text()
    assert form.add_key_button.text() == "Add key…"

    # Open inline editor: masked input.
    QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
    assert not form.key_editor.isHidden()
    assert form.key_input.echoMode() == QLineEdit.EchoMode.Password

    # Pressing Esc cancels inline edit and leaves Settings window open.
    QTest.keyClicks(form.key_input, "should-not-save")
    QTest.keyClick(form.key_input, Qt.Key.Key_Escape)
    app.processEvents()
    assert form.key_editor.isHidden()
    assert win.isVisible()
    assert key.has(host) is False

    # Invalid key shows inline error without echoing secret.
    QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
    bad = 'bad "key"'
    form.key_input.setText(bad)
    QTest.mouseClick(form.save_key_button, Qt.MouseButton.LeftButton)
    assert not form.key_editor.isHidden()
    assert form.key_error.text() and bad not in form.key_error.text()

    # Valid key saves to Keychain scoped by host, clears input.
    form.key_input.setText(secret)
    QTest.mouseClick(form.save_key_button, Qt.MouseButton.LeftButton)
    assert form.key_editor.isHidden()
    assert form.key_input.text() == ""
    assert key.read(host) == secret
    assert "Saved" in form.key_status.text()
    assert form.add_key_button.text() == "Replace key…"
    assert not form.remove_key_button.isHidden()

    # Switching to OpenAI shows OpenAI has no key saved yet (per-host isolation).
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    assert "No key saved" in form.key_status.text()
    assert "api.openai.com" in form.key_status.text()

    # Switch back to Gemini, replace key, apply config, verify key never written to config.toml.
    form.service_combo.setCurrentIndex(form.service_combo.findData("gemini"))
    QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
    form.key_input.setText(replacement)
    QTest.mouseClick(form.save_key_button, Qt.MouseButton.LeftButton)
    assert key.read(host) == replacement

    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("high"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    written = config.read_text(encoding="utf-8")
    assert replacement not in written and secret not in written

    # Remove key deletes it from Keychain.
    QTest.mouseClick(form.remove_key_button, Qt.MouseButton.LeftButton)
    assert key.has(host) is False
    assert "No key saved" in form.key_status.text()


def test_other_model_caution_validation_and_unlisted_config_preservation(config, make_window):
    # Pre-seed config.toml with an unlisted model slug for Gemini.
    config.parent.mkdir(parents=True)
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        'address = "https://generativelanguage.googleapis.com/v1beta/openai"\n'
        'model = "gemini-3.8-flash"\n'
        'thinking = "minimal"\n'
        'tier = ""\n',
        encoding="utf-8",
    )
    fake = FakeActions()
    win = make_window(fake.actions)
    form = win.model_form

    assert form.model_combo.currentData() == OTHER_MODEL
    assert not form.other_box.isHidden()
    assert form.other_input.text() == "gemini-3.8-flash"
    assert "Untested model" in form.other_caution.text()
    assert "vision" in form.other_caution.text()
    assert "structured JSON" in form.other_caution.text()
    assert not win.apply_button.isEnabled()  # unchanged from loaded config

    # Clearing custom model ID fails validation and disables Apply + Test connection.
    form.other_input.setText("   ")
    assert form.validation_error()
    assert not win.apply_button.isEnabled()
    assert not win.test_button.isEnabled()

    # Spaces fail validation too.
    form.other_input.setText("bad model name")
    assert form.validation_error()
    assert not win.apply_button.isEnabled()

    # Switching back to a tested model hides Other box and enables Apply.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.6-flash"))
    assert form.other_box.isHidden()
    assert not form.validation_error()
    assert win.apply_button.isEnabled()
    assert win.test_button.isEnabled()


def test_gemini_tier_and_thinking_and_test_connection_and_apply(config, until, make_window):
    fake = FakeActions()
    fake.test_gate = threading.Event()
    fake.test_result = Check("Model", True, "gemini-3.6-flash answers")
    applied = []
    win = make_window(fake.actions, on_applied=lambda: applied.append(True))
    form = win.model_form

    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.6-flash"))
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("medium"))
    QTest.mouseClick(form.priority_tier_button, Qt.MouseButton.LeftButton)
    assert win.apply_button.isEnabled()

    # Test connection runs asynchronously and shows feedback.
    QTest.mouseClick(win.test_button, Qt.MouseButton.LeftButton)
    assert not win.test_button.isEnabled()
    assert "Checking" in win.test_status.text()
    fake.test_gate.set()
    until(lambda: win.test_button.isEnabled())
    assert "answers" in win.test_status.text()
    assert fake.test_calls[0].model == "gemini-3.6-flash"
    assert fake.test_calls[0].tier == "priority"

    # Failure result displays inline without crashing.
    fake.test_result = Check("Model", False, "bad key")
    QTest.mouseClick(win.test_button, Qt.MouseButton.LeftButton)
    until(lambda: win.test_button.isEnabled() and "bad key" in win.test_status.text())

    # Apply saves canonical TOML that round-trips and invokes on_applied.
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    assert applied == [True]
    assert not win.apply_button.isEnabled()
    parsed = settings.parse(config.read_text(encoding="utf-8"))
    assert parsed.use == "cloud"
    assert parsed.cloud.model == "gemini-3.6-flash"
    assert parsed.cloud.thinking == "medium"
    assert parsed.cloud.tier == "priority"


def test_apply_reloads_controller_live_and_defers_while_request_runs(
    world, config, until, make_window
):
    reloaded = threading.Event()
    started_count = [0]

    def fake_start():
        started_count[0] += 1
        token = f"model-{started_count[0]}"
        if started_count[0] >= 2:
            reloaded.set()
        return token

    world.server.start = fake_start
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem == "")
    assert started_count[0] == 1

    fake = FakeActions()
    win = make_window(fake.actions, on_applied=world.controller.reload_model)
    form = win.model_form

    # Immediate reload when idle.
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("high"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    until(reloaded.is_set)
    assert started_count[0] == 2
    assert world.controller._model == "model-2"

    # Deferred reload while a request is mid-flight.
    running = threading.Event()
    release = threading.Event()

    def slow_script(desktop, on_event, confirm):
        running.set()
        release.wait(3.0)
        return Outcome("done", "Finished")

    world.script = slow_script
    world.controller.request("open Mail")
    until(running.is_set)

    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("low"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    time.sleep(0.05)
    assert started_count[0] == 2  # still waiting for the running request
    assert world.controller.reload_pending is True

    release.set()
    until(lambda: started_count[0] == 3 and world.controller._model == "model-3")
    until(lambda: world.mode == "ready")
    assert world.controller.reload_pending is False


def test_couldnt_start_panel_shows_open_settings_button(app, world, until):
    panel = Panel()
    opened = []
    panel.settings_requested.connect(lambda: opened.append(True))
    world.controller.state_changed.connect(panel.render_state)

    world.server.error = RuntimeError("No key for generativelanguage.googleapis.com yet.")
    world.controller.load()
    until(lambda: world.mode == "failed" and world.controller.can_retry)
    app.processEvents()

    assert panel.title.text() == "Couldn’t start"
    assert not panel.retry_button.isHidden()
    assert not panel.settings_button.isHidden()
    QTest.mouseClick(panel.settings_button, Qt.MouseButton.LeftButton)
    assert opened == [True]

    # Hidden again when not broken.
    panel.render_state(s.replace(s.ready(s.PanelState()), news=True))
    assert panel.settings_button.isHidden()
    panel.close()


def test_key_only_repair_reloads_without_changing_model(config, make_window):
    settings.save(settings.Settings())
    fake = FakeActions()
    applied = []
    win = make_window(fake.actions, on_applied=lambda: applied.append(True))
    form = win.model_form
    form.add_key_button.click()
    form.key_input.setText("replacement-secret")
    win.present()
    assert form.has_inline_edit()
    form.save_key_button.click()
    assert win.apply_button.isEnabled()
    win.apply_button.click()
    assert applied == [True]
    assert not win.apply_button.isEnabled()
    assert "replacement-secret" not in config.read_text()


def test_deferred_reload_keeps_answer_and_history_ready(ready, until):
    gate = threading.Event()
    entered = threading.Event()

    def answer(*args):
        entered.set()
        gate.wait(3)
        return Outcome("done", "Answered", answer="42")

    ready.script = answer
    ready.controller.request("How many?")
    until(entered.is_set)
    ready.controller.reload_model()
    gate.set()
    until(lambda: ready.server.started == 2 and ready.controller._loader is None)
    assert ready.controller.state.answer == "42"
    assert not ready.controller.state.running


def test_changing_draft_invalidates_connection_check(make_window, until, app):
    fake = FakeActions()
    fake.test_gate = threading.Event()
    win = make_window(fake.actions)
    win.test_button.click()
    until(lambda: bool(fake.test_calls))
    win.model_form.model_combo.setCurrentIndex(1)
    assert win.test_button.isEnabled()
    fake.test_gate.set()
    for worker in threading.enumerate():
        if worker.name == "test-cloud":
            worker.join(1)
    app.processEvents()
    assert not win.test_status.text()


def test_deleted_window_ignores_late_results(until, app):
    from PySide6.QtCore import QCoreApplication, QEvent

    fake = FakeActions()
    fake.test_gate = threading.Event()
    win = SettingsWindow(fake.actions)
    win.test_button.click()
    until(lambda: bool(fake.test_calls))
    win.close()
    win.deleteLater()
    QCoreApplication.sendPostedEvents(win, QEvent.Type.DeferredDelete)
    fake.test_gate.set()
    for worker in threading.enumerate():
        if worker.name == "test-cloud":
            worker.join(1)
    app.processEvents()


@pytest.mark.parametrize("cloud", [
    settings.Cloud("https://openrouter.ai/api/v1", "a/b", "low", "", "key"),
    settings.Cloud(tier="flex"),
    settings.Cloud("https://api.openai.com/v1/", "gpt-5.4", "low", "", "key"),
    settings.Cloud("http://localhost:8080/v1", "m", "low", "flex", "key"),
])
def test_values_written_by_hand_are_kept_and_are_no_change(cloud, config, make_window):
    settings.save(settings.Settings(cloud=cloud))
    win = make_window(FakeActions().actions)
    assert not win.apply_button.isEnabled()
    form = win.model_form
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("high"))
    assert win.apply()
    assert settings.load().cloud == replace(cloud, thinking="high")


def test_standard_replaces_a_tier_written_by_hand(config, make_window):
    settings.save(settings.Settings(cloud=settings.Cloud(tier="flex")))
    win = make_window(FakeActions().actions)
    win.model_form.priority_tier_button.click()
    win.model_form.standard_tier_button.click()
    assert win.apply() and settings.load().cloud.tier == ""


def test_going_to_another_service_and_back_shows_what_was_saved(config, make_window):
    saved = settings.Cloud(model="gemini-unlisted", thinking="high", tier="priority")
    settings.save(settings.Settings(cloud=saved))
    win = make_window(FakeActions().actions)
    combo = win.model_form.service_combo
    combo.setCurrentIndex(combo.findData("cerebras"))
    assert win.model_form.draft_cloud().model == "qwen-3.8-27b"
    combo.setCurrentIndex(combo.findData("gemini"))
    assert win.model_form.draft_cloud() == saved
    assert win.model_form.model_combo.currentData() == OTHER_MODEL
    assert not win.apply_button.isEnabled()


def test_server_is_only_checked_while_local_is_shown(config, make_window):
    checks: list[int] = []

    def check() -> Check:
        checks.append(1)
        return Check("Model server", True, "ok")

    win = make_window(replace(FakeActions().actions, check_local_server=check))
    assert not checks
    win.use_local_button.click()
    assert checks


def test_opening_settings_again_brings_it_back_from_the_dock(config, make_window, app):
    win = make_window(FakeActions().actions)
    win.showMinimized()
    app.processEvents()
    win.present()
    assert win.isVisible() and not win.isMinimized()


def test_settings_model_layout_is_unclipped_and_controls_stay_compact(config, make_window, app):
    from jumpseat.ui import theme

    win = make_window(FakeActions().actions)
    app.processEvents()

    # Model tab opens at scroll top with unclipped heading and comfortable height.
    assert win.model_scroll.verticalScrollBar().value() == 0
    top_in_viewport = win.model_title.mapTo(
        win.model_scroll.viewport(), win.model_title.rect().topLeft()
    ).y()
    assert top_in_viewport >= 12

    # Segmented controls stay vertically compact instead of stretching to 2-line row height.
    assert win.model_form.tier_group_frame.height() <= 38

    # Styled combobox uses non-native popup, widens to fit long labels, and updates palette.
    assert "combobox-popup: 0" in win.model_form.card.styleSheet()
    combo = win.model_form.service_combo
    combo.showPopup()
    app.processEvents()
    try:
        assert combo.view().minimumWidth() >= combo.width()
    finally:
        combo.hidePopup()

    # Window palette and icon are harmonized with the Jumpseat theme.
    assert not win.windowIcon().isNull()
    assert win.palette().color(win.backgroundRole()) == theme.current().surface


def test_gemini_and_cerebras_fetch_untested_models_into_dropdown(config, app, until, make_window):
    fake = FakeActions()
    calls: list[str] = []
    catalog: dict[str, list[tuple[str, str]]] = {
        "gemini": [
            ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite"),  # already tested -> not duplicated
            ("gemini-2.5-pro", "gemini-2.5-pro"),
            ("gemini-3.8-flash", "gemini-3.8-flash"),
        ],
        "cerebras": [
            ("qwen-3.8-27b", "qwen-3.8-27b"),  # already tested -> not duplicated
            ("gpt-oss-120b", "gpt-oss-120b"),
            ("llama-4-scout", "llama-4-scout"),
        ],
    }

    def list_service_models(service_id: str) -> list[tuple[str, str]]:
        calls.append(service_id)
        return list(catalog.get(service_id, []))

    actions = replace(fake.actions, list_service_models=list_service_models)
    win = make_window(actions)
    form = win.model_form

    # Without an API key saved, Gemini does not fetch and only shows tested models + Other model….
    assert calls == []
    model_ids = [
        form.model_combo.itemData(i)
        for i in range(form.model_combo.count())
        if form.model_combo.itemData(i) is not None
    ]
    assert model_ids == ["gemini-3.5-flash-lite", "gemini-3.6-flash", OTHER_MODEL]

    # Saving a Gemini API key fetches available models and lists untested ones in the dropdown.
    QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
    form.key_input.setText("AIza-live-list-key")
    QTest.mouseClick(form.save_key_button, Qt.MouseButton.LeftButton)
    until(lambda: form.model_combo.findData("gemini-2.5-pro") >= 0)
    assert calls == ["gemini"]
    model_ids = [
        form.model_combo.itemData(i)
        for i in range(form.model_combo.count())
        if form.model_combo.itemData(i) is not None
    ]
    assert model_ids == [
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-2.5-pro",
        "gemini-3.8-flash",
        OTHER_MODEL,
    ]
    # Header row is non-selectable and appears between tested and untested models.
    header_idx = form.model_combo.findText("Untested models")
    assert header_idx > form.model_combo.findData("gemini-3.6-flash")
    assert header_idx < form.model_combo.findData("gemini-2.5-pro")
    assert form.model_combo.itemData(header_idx) is None
    assert form.model_combo.model().item(header_idx).flags() == Qt.ItemFlag.NoItemFlags

    # Picking an untested model from the dropdown requires no text input and shows the caution banner.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.8-flash"))
    app.processEvents()
    assert form.other_box.isHidden()
    assert not form.untested_caution.isHidden()
    assert form.draft_cloud().model == "gemini-3.8-flash"
    assert win.apply_button.isEnabled()

    # Picking a tested model hides the untested caution banner.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.6-flash"))
    app.processEvents()
    assert form.untested_caution.isHidden()

    # Removing the key clears fetched models from the dropdown.
    QTest.mouseClick(form.remove_key_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert form.model_combo.findData("gemini-2.5-pro") == -1

    # Cerebras with an existing saved key and pre-configured untested model selects it directly.
    fake.keys["api.cerebras.ai"] = "csk-saved-key"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        'address = "https://api.cerebras.ai/v1"\n'
        'model = "gpt-oss-120b"\n'
        'thinking = "low"\n'
        'tier = ""\n',
        encoding="utf-8",
    )
    win.reload_from_disk()
    until(lambda: form.model_combo.findData("gpt-oss-120b") >= 0)
    assert form.model_combo.currentData() == "gpt-oss-120b"
    assert form.other_box.isHidden()
    assert not form.untested_caution.isHidden()
    assert not win.apply_button.isEnabled()


def test_service_model_list_handles_failures_local_mode_typing_and_open_popup(
    config, app, until, make_window
):
    from jumpseat.model.client import ModelError

    fake = FakeActions()
    fake.keys["generativelanguage.googleapis.com"] = "AIza-saved"
    calls: list[str] = []
    gate = threading.Event()
    should_fail = [False]

    def list_service_models(service_id: str) -> list[tuple[str, str]]:
        calls.append(service_id)
        gate.wait(3.0)
        if should_fail[0]:
            raise ModelError("network down")
        return [("gemini-2.5-pro", "gemini-2.5-pro"), ("gemini-3.8-flash", "gemini-3.8-flash")]

    # 1. Local mode never triggers a Gemini fetch when opening Settings.
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        'use = "local"\n[local]\nmodel = "4b"\n',
        encoding="utf-8",
    )
    gate.set()
    actions = replace(fake.actions, list_service_models=list_service_models)
    win = make_window(actions)
    form = win.model_form
    app.processEvents()
    assert calls == []

    # 2. Switching Local -> Cloud fetches; Cloud -> Local -> Cloud re-fetches after cancel.
    gate.clear()
    win.use_cloud_button.click()
    until(lambda: len(calls) == 1)
    win.use_local_button.click()
    gate.set()
    app.processEvents()
    win.use_cloud_button.click()
    until(lambda: len(calls) == 2 and form.model_combo.findData("gemini-2.5-pro") >= 0)

    # 3. Failed refresh keeps the cached list and explains via hint.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-2.5-pro"))
    should_fail[0] = True
    form.refresh_models()
    until(lambda: len(calls) == 3 and "Couldn’t refresh" in form.model_hint.text())
    assert form.model_combo.findData("gemini-2.5-pro") >= 0
    assert form.model_combo.currentData() == "gemini-2.5-pro"

    # 4. Late fetch result does not clobber what the user is typing in "Other model…".
    should_fail[0] = False
    gate.clear()
    form.refresh_models()
    until(lambda: len(calls) == 4)
    form.model_combo.setCurrentIndex(form.model_combo.findData(OTHER_MODEL))
    form.other_input.setText("gemini-2.5-pro")
    app.processEvents()
    gate.set()
    until(lambda: "Tested models first" in form.model_hint.text())
    assert form.model_combo.currentData() == OTHER_MODEL
    assert form.other_input.text() == "gemini-2.5-pro"
    assert not form.other_box.isHidden()

    # 5. Open dropdown defers repopulation until the popup closes.
    gate.clear()
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.5-flash-lite"))
    form.model_combo.showPopup()
    app.processEvents()
    form.refresh_models()
    until(lambda: len(calls) == 5)
    gate.set()
    until(lambda: form._pending_models_refresh)
    form.model_combo.hidePopup()
    app.processEvents()
    assert not form._pending_models_refresh


def test_memory_sliders_visibility_keyboard_save_and_preservation(app, config, make_window):
    fake = FakeActions()
    applied: list[bool] = []
    memory_events: list[bool] = []
    win = make_window(
        fake.actions,
        on_applied=lambda: applied.append(True),
        on_memory_changed=lambda: memory_events.append(True),
    )

    card = win.memory_card
    req_slider = card.requests_slider
    min_slider = card.minutes_slider

    # Shown for Cloud with default values, current-value labels, keyboard focus, and screen-reader names.
    assert not card.isHidden()
    assert req_slider.value() == 5 and card.requests_value.text() == "5"
    assert min_slider.value() == 10 and card.minutes_value.text() == "10 minutes"
    assert req_slider.accessibleName() == "Requests to remember"
    assert min_slider.accessibleName() == "Forget after"
    assert req_slider.focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert min_slider.focusPolicy() == Qt.FocusPolicy.StrongFocus

    # Hidden when Local is chosen; shown again when switching back to Cloud.
    win.use_local_button.click()
    app.processEvents()
    assert card.isHidden()
    win.use_cloud_button.click()
    app.processEvents()
    assert not card.isHidden()

    # Keyboard movement updates label, saves immediately, and notifies without reloading the model.
    req_slider.setFocus()
    QTest.keyClick(req_slider, Qt.Key.Key_Left)
    app.processEvents()
    assert req_slider.value() == 4 and card.requests_value.text() == "4"
    assert settings.parse(config.read_text(encoding="utf-8")).remember_requests == 4
    assert len(memory_events) == 1 and applied == []

    min_slider.setFocus()
    QTest.keyClick(min_slider, Qt.Key.Key_Right)
    app.processEvents()
    assert min_slider.value() == 11 and card.minutes_value.text() == "11 minutes"
    assert settings.parse(config.read_text(encoding="utf-8")).remember_minutes == 11
    assert len(memory_events) == 2 and applied == []

    # Setting 0 shows off and survives a restart (a fresh SettingsWindow).
    req_slider.setValue(0)
    app.processEvents()
    assert card.requests_value.text() == "0 (off)"
    assert settings.parse(config.read_text(encoding="utf-8")).remember_requests == 0

    reopened = make_window(fake.actions)
    assert reopened.memory_card.requests_slider.value() == 0
    assert reopened.memory_card.requests_value.text() == "0 (off)"
    assert reopened.memory_card.minutes_slider.value() == 11
    assert reopened.memory_card.minutes_value.text() == "11 minutes"

    # Applying the Model tab or another setting preserves the Memory slider values.
    reopened.model_form.thinking_combo.setCurrentIndex(
        reopened.model_form.thinking_combo.findData("low")
    )
    assert reopened.apply()
    reopened.apply_approve("nothing")
    saved = settings.parse(config.read_text(encoding="utf-8"))
    assert saved.remember_requests == 0 and saved.remember_minutes == 11
    assert saved.cloud.thinking == "low" and saved.approve == "nothing"

    # Scrolling the tab with the pointer over a slider doesn't change it.
    before, slider = config.read_text(encoding="utf-8"), reopened.memory_card.minutes_slider
    at = QPointF(slider.rect().center())
    app.sendEvent(slider, QWheelEvent(at, slider.mapToGlobal(at), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                                      Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    assert slider.value() == 11 and config.read_text(encoding="utf-8") == before

    # An invalid settings file is not overwritten when moving a slider.
    broken = "remember_requests = 99\n"
    config.write_text(broken, encoding="utf-8")
    reopened.memory_card.requests_slider.setValue(3)
    app.processEvents()
    assert config.read_text(encoding="utf-8") == broken
    assert reopened.memory_card.requests_slider.value() == 0
    assert not reopened.memory_card.error_label.isHidden()


def test_memory_slider_applies_to_next_request_without_reloading_model(
    app, config, make_window, world, until, monkeypatch
):
    from jumpseat.app import ChosenModel, real_parts

    # Controller.reload_memory calls server.reload_memory without restarting the model.
    reloads: list[bool] = []
    world.server.reload_memory = lambda: reloads.append(True)
    world.controller.load()
    until(lambda: world.server.started == 1)
    world.controller.reload_memory()
    assert reloads == [True] and world.server.started == 1

    # End-to-end: Settings slider -> config.toml -> ChosenModel.reload_memory -> next Request's Memory.
    settings.save(settings.Settings(use="cloud"))
    created: list[object] = []

    def fake_make_agent(desktop, model, on_event, confirm, mode="some", dry_run=False, **kwargs):
        created.append(kwargs["memory"])
        return object()

    monkeypatch.setattr("jumpseat.app.make_agent", fake_make_agent)
    monkeypatch.setattr("jumpseat.voice.languages.infer_languages", lambda: ("en",))
    parts = real_parts()
    chosen: ChosenModel = parts.server()
    chosen.reload_memory()

    fake = FakeActions()
    win = make_window(fake.actions, on_memory_changed=chosen.reload_memory)
    win.memory_card.requests_slider.setValue(2)
    win.memory_card.minutes_slider.setValue(15)
    app.processEvents()

    parts.agent(None, object(), lambda _: None, lambda _: True, "some")
    assert created[-1].places == 2
    assert created[-1].known == 15 * 60
