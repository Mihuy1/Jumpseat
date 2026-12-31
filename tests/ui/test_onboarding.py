"""Offscreen QTest tests for Onboarding and Settings re-entry."""
from __future__ import annotations

import threading
import tomllib
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QLineEdit, QProgressBar, QPushButton, QRadioButton

from jumpseat import settings
from jumpseat.model.server import DownloadCancelled, DownloadProgress
from jumpseat.never import Never
from jumpseat.ui import theme
from jumpseat.ui.cloud_form import CUSTOM_SERVICE, OTHER_MODEL, semantic_colors
from jumpseat.ui.doctor import Check, CheckState
from jumpseat.ui.onboarding import OnboardingWindow
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions


class FakeOnboardingActions:
    """In-memory SetupActions seam covering Cloud, OAuth, Local, and Permissions."""

    def __init__(self) -> None:
        self.keys: dict[str, str] = {}
        self.chatgpt_signed_in = False
        self.chatgpt_models = [("gpt-5.4", "GPT-5.4"), ("gpt-5.4-mini", "GPT-5.4 Mini")]
        self.test_calls: list[settings.Cloud] = []
        self.test_result = Check("Model", True, "answers")
        self.oauth_started = threading.Event()
        self.oauth_cancelled = threading.Event()
        self.oauth_gate: threading.Event | None = None
        self.oauth_url = "https://auth.example.test/authorize?state=abc"
        self.oauth_calls: list[str] = []
        self.missing: dict[str, list[str]] = {
            "4b": ["Holo-3.1-4B.Q4_K_M.gguf", "Holo-3.1-4B.mmproj-f16.gguf"],
            "9b": ["Holo-3.1-9B.Q4_K_M.gguf", "Holo-3.1-9B.mmproj-f16.gguf"],
        }
        self.free_gb: float | None = 18.4
        self.server_check = Check("Model server", True, "version: b13584")
        self.download_calls: list[str] = []
        self.download_started = threading.Event()
        self.download_gate: threading.Event | None = None
        self.checks = [
            Check("Accessibility", False, "not allowed", "Turn on Terminal in Accessibility."),
            Check("Screen recording", True, "allowed", required=False),
            Check("Microphone", True, "macOS will ask the first time you talk",
                  state=CheckState.WILL_ASK),
        ]
        self.check_calls = 0
        self.check_error: Exception | None = None
        self.opened_panes: list[str] = []
        self.actions = SetupActions(
            has_key=lambda host: host in self.keys,
            save_key=self._save_key,
            delete_key=lambda host: self.keys.pop(host, None) is not None,
            test_cloud=self._test_cloud,
            cached_chatgpt_models=lambda: list(self.chatgpt_models) if self.chatgpt_signed_in else None,
            login_chatgpt=self._login_chatgpt,
            logout_chatgpt=self._logout_chatgpt,
            list_chatgpt_models=lambda: list(self.chatgpt_models),
            login_openrouter=self._login_openrouter,
            logout_openrouter=lambda: self.keys.pop("openrouter.ai", None) is not None,
            local_model_missing=lambda size: list(self.missing.get(size, [])),
            check_local_server=lambda: self.server_check,
            available_memory_gb=lambda: self.free_gb,
            download_local_model=self._download,
            check_system=self._check_system,
            open_system_settings=lambda pane: self.opened_panes.append(pane),
        )

    def _save_key(self, host: str, value: str) -> None:
        from jumpseat.model import key
        from jumpseat.model.client import ModelError

        if not key.usable(value):
            raise ModelError("This is not a key.")
        self.keys[host] = value

    def _test_cloud(self, cloud: settings.Cloud) -> Check:
        self.test_calls.append(cloud)
        return self.test_result

    def _login_chatgpt(self, *, on_url=None, cancel_event=None):
        self.oauth_calls.append("chatgpt")
        self.oauth_started.set()
        if on_url is not None:
            on_url(self.oauth_url)
        if self.oauth_gate is not None:
            while not self.oauth_gate.wait(0.01):
                if cancel_event is not None and cancel_event.is_set():
                    self.oauth_cancelled.set()
                    raise RuntimeError("Sign-in cancelled.")
        if cancel_event is not None and cancel_event.is_set():
            self.oauth_cancelled.set()
            raise RuntimeError("Sign-in cancelled.")
        self.chatgpt_signed_in = True
        return object(), list(self.chatgpt_models)

    def _logout_chatgpt(self) -> bool:
        self.chatgpt_signed_in = False
        return True

    def _login_openrouter(self, *, on_url=None, cancel_event=None):
        self.oauth_calls.append("openrouter")
        self.oauth_started.set()
        if on_url is not None:
            on_url(self.oauth_url)
        if self.oauth_gate is not None:
            while not self.oauth_gate.wait(0.01):
                if cancel_event is not None and cancel_event.is_set():
                    self.oauth_cancelled.set()
                    raise RuntimeError("Sign-in cancelled.")
        self.keys["openrouter.ai"] = "sk-or-scoped-123"
        return "sk-or-scoped-123"

    def _download(self, size: str, on_progress, cancel: threading.Event):
        self.download_calls.append(size)
        self.download_started.set()
        filename = f"Holo-3.1-{size.upper()}.Q4_K_M.gguf"
        if on_progress is not None:
            on_progress(DownloadProgress(filename, 1, 2, 40, 100))
        if self.download_gate is not None:
            while not self.download_gate.wait(0.01):
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled("Download cancelled.")
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Download cancelled.")
        if on_progress is not None:
            on_progress(DownloadProgress(filename, 1, 2, 100, 100))
        self.missing[size] = []
        return f"/cache/{filename}", f"/cache/Holo-3.1-{size.upper()}.mmproj-f16.gguf"

    def _check_system(self) -> list[Check]:
        self.check_calls += 1
        if self.check_error is not None:
            raise self.check_error
        return list(self.checks)


@pytest.fixture
def make_onboarding(app, config):
    windows: list[OnboardingWindow] = []

    def create(
        actions: SetupActions,
        *,
        first_run: bool = True,
        on_finished=None,
        on_cancelled=None,
    ) -> OnboardingWindow:
        win = OnboardingWindow(
            actions,
            first_run=first_run,
            on_finished=on_finished,
            on_cancelled=on_cancelled,
        )
        win.show()
        app.processEvents()
        windows.append(win)
        return win

    yield create
    for win in windows:
        win.close()
        win.deleteLater()
    app.processEvents()


def test_step_one_disclosures_and_no_config_written_until_finish(app, config, make_onboarding):
    fake = FakeOnboardingActions()
    win = make_onboarding(fake.actions, first_run=True)

    assert win.current_step() == 1
    assert win.selected_use() == "cloud"
    assert not config.exists()
    assert win.back_button.isHidden()
    assert win.next_button.text() == "Continue"
    assert [button.text() for button in win.step_buttons.values()] == [
        "1  Model", "2  Setup", "3  Speech", "4  Permissions",
    ]

    # Plain disclosures for Cloud, Local, and always-blocked protections.
    cloud_text = win.mode_cloud_card.text() + " " + win.cloud_disclosure.text()
    local_text = win.mode_local_card.text() + " " + win.local_disclosure.text()
    assert "Request" in cloud_text
    assert "Current window" in cloud_text
    assert "5 GB" in local_text
    assert "16 GB" in local_text
    assert "Blocked" in win.blocked_note.text()
    assert "Approval mode" in win.blocked_note.text()

    # Switching to Local updates the selection without writing config.
    QTest.mouseClick(win.mode_local_card, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win.selected_use() == "local"
    assert not config.exists()


def test_cloud_onboarding_excludes_custom_supports_key_other_model_and_test(
    app, config, make_onboarding, until
):
    fake = FakeOnboardingActions()
    finished: list[settings.Settings] = []
    cancelled: list[bool] = []
    win = make_onboarding(
        fake.actions,
        first_run=True,
        on_finished=finished.append,
        on_cancelled=lambda: cancelled.append(True),
    )

    # Go to Step 2 (Cloud).
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win.current_step() == 2

    cf = win.cloud_form
    assert not cf.allow_custom
    service_ids = [cf.service_combo.itemData(i) for i in range(cf.service_combo.count())]
    assert service_ids == ["gemini", "openai", "openrouter", "cerebras"]
    assert CUSTOM_SERVICE not in service_ids

    # Enter an API key (stored in fake Keychain, never config.toml).
    QTest.mouseClick(cf.add_key_button, Qt.MouseButton.LeftButton)
    cf.key_input.setText("AIza-secret-onboarding-key")
    QTest.mouseClick(cf.save_key_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert fake.keys["generativelanguage.googleapis.com"] == "AIza-secret-onboarding-key"

    # Choose "Other model…" and verify caution note + validation guard.
    cf.model_combo.setCurrentIndex(cf.model_combo.findData(OTHER_MODEL))
    app.processEvents()
    assert not cf.other_box.isHidden()
    assert "Untested model" in cf.other_caution.text()
    assert not win.next_button.isEnabled()

    cf.other_input.setText("gemini-custom-preview")
    app.processEvents()
    assert win.next_button.isEnabled()

    # Inline Test connection check.
    QTest.mouseClick(win.test_button, Qt.MouseButton.LeftButton)
    until(lambda: len(fake.test_calls) == 1 and win.test_status.text() == "answers")
    assert fake.test_calls[0].model == "gemini-custom-preview"

    # Continue through Speech to Permissions.
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    assert win.current_step() == 3
    assert win.next_button.text() == "Next"
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and win.recheck_button.isEnabled())
    assert win.current_step() == 4
    assert win.next_button.text() == "Finish setup"
    assert not config.exists()

    # Open System Settings button works for Accessibility.
    QTest.mouseClick(win.permissions_list.rows["accessibility"].open_button,
                     Qt.MouseButton.LeftButton)
    assert fake.opened_panes == ["accessibility"]

    # Finish setup writes config.toml without secrets, closes cleanly, does not cancel.
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert config.exists()
    text = config.read_text(encoding="utf-8")
    assert "AIza-secret-onboarding-key" not in text
    saved = settings.parse(text)
    assert saved.use == "cloud"
    assert saved.cloud.model == "gemini-custom-preview"
    assert len(finished) == 1
    assert cancelled == []
    assert not win.isVisible()


def test_cloud_onboarding_oauth_waiting_copy_cancel_and_live_chatgpt_models(
    app, config, make_onboarding, until
):
    fake = FakeOnboardingActions()
    fake.oauth_gate = threading.Event()
    win = make_onboarding(fake.actions, first_run=True)

    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    cf = win.cloud_form

    # Switch to OpenAI (defaults to Sign in with ChatGPT).
    cf.service_combo.setCurrentIndex(cf.service_combo.findData("openai"))
    app.processEvents()
    assert not cf.oauth_row.isHidden()

    # Start OAuth, verify inline wait state, Copy link, and Cancel.
    QTest.mouseClick(cf.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.oauth_started.is_set() and cf.copy_link_button.isEnabled())
    assert not cf.oauth_wait_row.isHidden()

    QTest.mouseClick(cf.copy_link_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert QGuiApplication.clipboard().text() == fake.oauth_url

    QTest.mouseClick(cf.oauth_cancel_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.oauth_cancelled.is_set())
    assert cf.oauth_wait_row.isHidden()
    assert "cancelled" in cf.oauth_error.text().lower()

    # Complete ChatGPT sign-in and verify live model list populates.
    fake.oauth_gate.set()
    QTest.mouseClick(cf.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.chatgpt_signed_in and not cf.is_oauth_running())
    model_ids = [
        cf.model_combo.itemData(i)
        for i in range(cf.model_combo.count())
        if cf.model_combo.itemData(i) not in (None, OTHER_MODEL)
    ]
    assert model_ids == ["gpt-5.4", "gpt-5.4-mini"]

    # Also verify OpenRouter browser sign-in button is present.
    cf.service_combo.setCurrentIndex(cf.service_combo.findData("openrouter"))
    app.processEvents()
    assert "OpenRouter" in cf.oauth_action_button.text()

    # Go back to OpenAI and finish setup -> writes auth = "chatgpt" with the first live ChatGPT model.
    cf.service_combo.setCurrentIndex(cf.service_combo.findData("openai"))
    app.processEvents()
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls >= 1)
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    saved = settings.parse(config.read_text(encoding="utf-8"))
    assert saved.use == "cloud"
    assert saved.cloud.address == "https://api.openai.com/v1"
    assert saved.cloud.auth == "chatgpt"
    assert saved.cloud.model == "gpt-5.4"


def test_local_onboarding_select_9b_download_cancel_and_finish(
    app, config, make_onboarding, until
):
    fake = FakeOnboardingActions()
    fake.download_gate = threading.Event()
    win = make_onboarding(fake.actions, first_run=True)

    QTest.mouseClick(win.mode_local_card, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert win.current_step() == 2

    lf = win.local_form
    assert not lf.isHidden()
    assert "18.4 GB" in lf.status_detail.text()

    # Select Holo 3.1 9B.
    QTest.mouseClick(lf.card_9b, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert lf.selected_model() == "9b"

    # Start download, verify progress bar and Cancel.
    QTest.mouseClick(lf.download_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.download_started.is_set() and not lf.progress_box.isHidden())
    until(lambda: lf.progress_bar.value() == 40)
    assert not win.next_button.isEnabled()

    QTest.mouseClick(lf.cancel_download_button, Qt.MouseButton.LeftButton)
    until(lambda: not lf.is_downloading())
    assert "cancelled" in lf.download_message.text().lower()
    assert win.next_button.isEnabled()

    # Complete download, continue through Speech and Permissions, then save [local].
    fake.download_gate.set()
    QTest.mouseClick(lf.download_button, Qt.MouseButton.LeftButton)
    until(lambda: not lf.is_downloading() and fake.missing["9b"] == [])
    assert not config.exists()

    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 1 and win.recheck_button.isEnabled())
    assert win.current_step() == 4
    assert "right Option" in win.usage_hint.text()

    QTest.mouseClick(win.next_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    saved = settings.parse(config.read_text(encoding="utf-8"))
    assert saved.use == "local"
    assert saved.local.model == "9b"


def speech_button(window, text):
    return next(button for button in window.findChildren(QPushButton)
                if button.isVisible() and button.text() == text)


def test_speech_next_downloads_top_recommendation_and_shows_inline_progress_on_back(
    config, make_onboarding, until,
):
    fake = FakeOnboardingActions()
    downloads = []
    cancelled = threading.Event()

    def download(model, report, cancel):
        downloads.append(model)
        report(50_000_000, 200_000_000)
        if cancel.wait(3):
            cancelled.set()

    win = make_onboarding(replace(
        fake.actions,
        infer_speech_languages=lambda: ("en-GB", "fi-FI"),
        available_disk_gb=lambda: 10,
        speech_model_cached=lambda _: False,
        download_speech_model=download,
    ))
    win.mode_local_card.click()
    win.next_button.click()
    assert not win.step_buttons[4].isEnabled()
    win.next_button.click()
    assert win.current_step() == 3
    assert speech_button(win, "Local").isChecked()
    assert speech_button(win, "English  ×") and speech_button(win, "Finnish  ×")
    selected = [button.text() for button in win.findChildren(QRadioButton)
                if button.isVisible() and button.isChecked()]
    assert selected == ["Parakeet Ultra"]
    assert downloads == []

    win.next_button.click()
    assert win.current_step() == 4
    until(lambda: fake.check_calls == 1 and downloads == ["parakeet-ultra"])
    assert win.next_button.isEnabled() and not config.exists()

    win.back_button.click()
    until(lambda: any(bar.isVisible() and bar.value() == 25
                      for bar in win.findChildren(QProgressBar)))
    assert any(label.isVisible() and "50.0 MB / 200.0 MB" == label.text()
               for label in win.findChildren(QLabel))
    win.close()
    until(cancelled.is_set)
    assert not config.exists()


def speech_radio(window, text):
    return next(radio for radio in window.findChildren(QRadioButton)
                if radio.isVisible() and radio.text() == text)


def test_recommended_speech_model_follows_the_languages_until_one_is_picked(make_onboarding):
    fake = FakeOnboardingActions()
    win = make_onboarding(replace(fake.actions, infer_speech_languages=lambda: ("en", "fi")))
    win.mode_local_card.click()
    win.next_button.click()
    win.next_button.click()
    assert speech_radio(win, "Parakeet Ultra").isChecked()
    speech_button(win, "Finnish  ×").click()
    assert speech_radio(win, "Parakeet Unified 0.6B").isChecked()
    speech_radio(win, "Moonshine Small").click()
    speech_button(win, "English  ×").click()
    assert speech_radio(win, "Moonshine Small").isChecked()


def test_a_superseded_speech_download_is_cancelled_and_escape_stops_the_current_one(
    config, make_onboarding, until,
):
    fake = FakeOnboardingActions()
    fake.keys[settings.GEMINI_HOST] = "test-gemini-speech-key"
    jobs: list[tuple[str, threading.Event]] = []

    def download(model, report, cancel):
        jobs.append((model, cancel))
        cancel.wait(3)

    win = make_onboarding(replace(
        fake.actions, speech_model_cached=lambda _: False, download_speech_model=download,
        test_cloud_speech=lambda speech: Check("Speech model connection", True, "reachable"),
    ))
    win.mode_local_card.click()
    for _ in range(3):
        win.next_button.click()
    until(lambda: len(jobs) == 1)
    first_model, first = jobs[0]

    win.back_button.click()
    speech_radio(win, "Moonshine Small").click()
    win.next_button.click()
    until(lambda: len(jobs) == 2)
    assert first.is_set() and first_model != "moonshine-streaming-small"
    assert jobs[1][0] == "moonshine-streaming-small" and not jobs[1][1].is_set()

    win.back_button.click()
    assert speech_radio(win, "Moonshine Small").isChecked()  # not reset to the recommendation
    speech_button(win, "Cloud").click()
    speech_button(win, "Test connection").click()
    until(win.next_button.isEnabled)
    win.next_button.click()
    assert jobs[1][1].is_set() and len(jobs) == 2

    win.back_button.click()
    speech_button(win, "Local").click()
    win.next_button.click()
    until(lambda: len(jobs) == 3)
    win.back_button.click()
    QTest.keyClick(win, Qt.Key.Key_Escape)
    assert jobs[2][1].is_set() and win.isVisible()


def test_only_a_test_of_the_current_model_and_key_unlocks_cloud_speech(
    app, config, make_onboarding, until,
):
    fake = FakeOnboardingActions()
    fake.keys[settings.GEMINI_HOST] = "test-gemini-speech-key"
    release = threading.Event()

    def validate(speech):
        assert release.wait(3)
        return Check("Speech model connection", True, "Gemini is reachable")

    win = make_onboarding(replace(fake.actions, test_cloud_speech=validate))
    win.mode_local_card.click()
    win.next_button.click()
    win.next_button.click()
    speech_button(win, "Cloud").click()
    before = set(threading.enumerate())
    speech_button(win, "Test connection").click()
    speech_radio(win, "Gemini 3.5 Flash-Lite").click()  # while the first model is still being tested
    release.set()
    for worker in set(threading.enumerate()) - before:
        worker.join(3)
    app.processEvents()
    assert not win.next_button.isEnabled()

    def test_again():
        speech_button(win, "Test connection").click()
        until(win.next_button.isEnabled)

    test_again()
    speech_button(win, "Replace key…").click()
    assert not win.next_button.isEnabled()  # a half-entered key is not the tested one
    next(field for field in win.findChildren(QLineEdit)
         if field.isVisible() and field.accessibleName() == "Gemini API key"
         ).setText("another-gemini-key")
    speech_button(win, "Save key").click()
    assert not win.next_button.isEnabled()
    test_again()


def test_gemini_key_is_shared_between_the_setup_and_speech_steps(
    app, config, make_onboarding, until,
):
    fake = FakeOnboardingActions()
    win = make_onboarding(replace(
        fake.actions,
        test_cloud_speech=lambda speech: Check("Speech model connection", True, "reachable"),
    ))
    # A local main model first, so that the key is first saved on the Speech step.
    win.mode_local_card.click()
    win.next_button.click()
    win.next_button.click()
    speech_button(win, "Cloud").click()
    next(field for field in win.findChildren(QLineEdit)
         if field.isVisible() and field.accessibleName() == "Gemini API key"
         ).setText("first-gemini-key")
    speech_button(win, "Save key").click()
    speech_button(win, "Test connection").click()
    until(win.next_button.isEnabled)

    win.step_buttons[1].click()
    win.mode_cloud_card.click()
    win.next_button.click()
    assert win.next_button.isEnabled()  # Setup sees the key saved on the Speech step

    win.cloud_form.key_input.setText("second-gemini-key")
    win.cloud_form.save_key_button.click()
    assert not win.step_buttons[4].isEnabled()  # Speech has to test the new key


def test_rerun_saves_edited_speech_languages_without_downloading_a_cached_model(
    config, make_onboarding,
):
    original = settings.Speech(model="parakeet-ultra", languages=("en", "fi"))
    settings.save(settings.Settings(use="local", speech=original))
    fake = FakeOnboardingActions()
    downloads = []
    win = make_onboarding(replace(
        fake.actions,
        speech_model_cached=lambda model: model == original.model,
        download_speech_model=lambda model, *_: downloads.append(model),
    ), first_run=False)
    win.next_button.click()
    win.next_button.click()
    speech_button(win, "English  ×").click()
    win.step_buttons[4].click()
    assert win.current_step() == 4
    win.next_button.click()
    assert tomllib.loads(config.read_text())["speech"] == {
        "use": "local", "model": "parakeet-ultra", "languages": ["fi"],
    }
    assert downloads == []


@pytest.mark.parametrize("saved_key", [False, True])
def test_cloud_speech_requires_successful_gemini_test_and_saves_choice(
    config, make_onboarding, until, saved_key,
):
    fake = FakeOnboardingActions()
    secret = "test-gemini-speech-key"
    if saved_key:
        fake.keys[settings.GEMINI_HOST] = secret
    probes = []
    result = Check("Speech model connection", False, "Rejected", "Gemini rejected the key.")

    def validate(speech):
        probes.append((speech, fake.keys[settings.GEMINI_HOST]))
        return result

    win = make_onboarding(replace(fake.actions, test_cloud_speech=validate))
    win.mode_local_card.click()
    win.next_button.click()
    win.next_button.click()
    speech_button(win, "Cloud").click()
    assert not any(label.isVisible() and "Spoken audio is sent to Google Gemini" in label.text()
                   for label in win.findChildren(QLabel))
    test = speech_button(win, "Test connection")
    assert test.isEnabled() == saved_key
    if not saved_key:
        key_input = next(field for field in win.findChildren(QLineEdit)
                         if field.isVisible() and field.accessibleName() == "Gemini API key")
        key_input.setText(secret)
        speech_button(win, "Save key").click()
    assert test.isEnabled() and not win.next_button.isEnabled()
    assert not win.step_buttons[4].isEnabled()
    test.click()
    until(lambda: len(probes) == 1 and test.isEnabled())
    error_label = next(label for label in win.findChildren(QLabel)
                       if label.isVisible() and label.text() == "Gemini rejected the key.")
    assert theme.css(theme.current().accent) in error_label.styleSheet()
    assert not win.next_button.isEnabled()
    assert not win.finish()
    assert not config.exists()

    result = Check("Speech model connection", True, "Gemini is reachable")
    test.click()
    until(win.next_button.isEnabled)
    ok_label = next(label for label in win.findChildren(QLabel)
                    if label.isVisible() and label.text() == "Gemini is reachable")
    assert semantic_colors(theme.current())["ok"] in ok_label.styleSheet()
    speech_radio(win, "Gemini 3.5 Flash-Lite").click()
    assert not win.next_button.isEnabled()
    test.click()
    until(win.next_button.isEnabled)
    win.next_button.click()
    assert win.current_step() == 4
    assert win.next_button.isEnabled() and not config.exists()
    win.next_button.click()
    saved = tomllib.loads(config.read_text())
    assert saved["use"] == "local"
    assert saved["speech"] == {"use": "cloud", "model": "gemini-3.5-flash-lite"}
    assert probes[-1] == (settings.Speech("cloud", "gemini-3.5-flash-lite"), secret)
    assert len(probes) == 3
    assert secret not in config.read_text()


def test_permissions_screen_live_status_and_recheck(app, config, make_onboarding, until):
    fake = FakeOnboardingActions()
    win = make_onboarding(fake.actions, first_run=True)

    win.go_to_step(4)
    until(lambda: fake.check_calls == 1 and win.recheck_button.isEnabled())
    rows = win.permissions_list.rows
    assert rows["accessibility"].status_badge.text() == "Not allowed"
    assert rows["screen"].status_badge.text() == "Allowed"
    assert rows["microphone"].status_badge.text() == "Will ask on first use"

    # Simulate granting Accessibility and clicking Re-check.
    fake.checks[0] = Check("Accessibility", True, "allowed")
    QTest.mouseClick(win.recheck_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.check_calls == 2 and win.recheck_button.isEnabled())
    assert rows["accessibility"].status_badge.text() == "Allowed"

    # Open System Settings links for Screen Recording and Microphone.
    QTest.mouseClick(rows["screen"].open_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(rows["microphone"].open_button, Qt.MouseButton.LeftButton)
    assert fake.opened_panes == ["screen", "microphone"]


def test_permissions_screen_shows_a_failed_check_logs_it_and_checks_again(
    app, config, make_onboarding, until, caplog
):
    fake = FakeOnboardingActions()

    fake.check_error = OSError("vm_stat is missing\nsecond line")
    win = make_onboarding(fake.actions, first_run=True)
    win.go_to_step(4)
    until(lambda: fake.check_calls == 1 and win.recheck_button.isEnabled())
    assert win.permissions_status.text() == "Couldn’t check: vm_stat is missing"
    rows = win.permissions_list.rows
    assert {row.status_badge.text() for row in rows.values()} == {"Unknown"}
    [record] = [r for r in caplog.records if r.name.startswith("jumpseat.")]
    assert record.levelname == "ERROR" and record.exc_info[0] is OSError

    fake.check_error = None
    win.recheck_button.click()
    until(lambda: fake.check_calls == 2 and win.recheck_button.isEnabled())
    assert rows["accessibility"].status_badge.text() == "Not allowed"
    assert win.permissions_status.text() == "Allow the required item, then click Re-check."


def test_closing_unfinished_first_run_emits_cancelled_without_creating_config(
    app, config, make_onboarding
):
    fake = FakeOnboardingActions()
    cancelled: list[bool] = []
    win = make_onboarding(
        fake.actions,
        first_run=True,
        on_cancelled=lambda: cancelled.append(True),
    )

    QTest.keyClick(win, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert not win.isVisible()
    assert cancelled == [True]
    assert not config.exists()


def test_settings_reentry_preserves_config_on_early_close_and_keeps_never_on_finish(
    app, config, make_onboarding
):
    original = settings.Settings(
        use="cloud",
        cloud=settings.Cloud(
            address="https://api.cerebras.ai/v1",
            model="qwen-3-32b",
            thinking="low",
        ),
        never=Never(apps=("Discord",), sites=("mybank.example",)),
        approve="nothing",
    )
    settings.save(original)
    before_text = config.read_text(encoding="utf-8")

    fake = FakeOnboardingActions()
    reloaded: list[bool] = []
    win_onboard: list[OnboardingWindow] = []

    def open_rerun():
        w = make_onboarding(
            fake.actions,
            first_run=False,
            on_finished=lambda _: reloaded.append(True),
        )
        win_onboard.append(w)

    settings_win = SettingsWindow(fake.actions, on_run_setup=open_rerun)
    settings_win.show()
    app.processEvents()
    try:
        settings_win.select_tab("system")
        app.processEvents()
        QTest.mouseClick(settings_win.system_tab.run_setup_button, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert len(win_onboard) == 1

        # Closing early leaves config untouched and does not reload.
        first = win_onboard[0]
        first.select_use("local")
        first.close()
        app.processEvents()
        assert config.read_text(encoding="utf-8") == before_text
        assert reloaded == []

        # Re-open, switch to local, finish -> saves [local] and preserves [never].
        QTest.mouseClick(settings_win.system_tab.run_setup_button, Qt.MouseButton.LeftButton)
        app.processEvents()
        second = win_onboard[1]
        second.select_use("local")
        second.finish()
        app.processEvents()
        saved = settings.parse(config.read_text(encoding="utf-8"))
        assert saved.use == "local"
        assert saved.approve == "nothing"
        assert saved.never.apps == ("Discord",)
        assert saved.never.sites == ("mybank.example",)
        assert reloaded == [True]
    finally:
        settings_win.close()
        settings_win.deleteLater()
        app.processEvents()


def test_restyle_light_and_dark_keeps_onboarding_valid(app, config, make_onboarding):
    fake = FakeOnboardingActions()
    win = make_onboarding(fake.actions, first_run=True)
    win.restyle()
    win.go_to_step(2)
    win.restyle()
    win.go_to_step(3)
    win.restyle()
    win.go_to_step(4)
    win.restyle()
    assert win.isVisible()


def test_escape_on_step_two_cancels_active_oauth_without_closing_window(
    app, config, make_onboarding, until
):
    fake = FakeOnboardingActions()
    fake.oauth_gate = threading.Event()
    cancelled: list[bool] = []
    win = make_onboarding(
        fake.actions,
        first_run=True,
        on_cancelled=lambda: cancelled.append(True),
    )

    win.go_to_step(2)
    win.cloud_form.service_combo.setCurrentIndex(win.cloud_form.service_combo.findData("openai"))
    app.processEvents()
    QTest.mouseClick(win.cloud_form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.oauth_started.is_set() and win.cloud_form.is_oauth_running())

    QTest.keyClick(win, Qt.Key.Key_Escape)
    until(lambda: fake.oauth_cancelled.is_set())
    assert win.isVisible()
    assert cancelled == []
    assert not config.exists()


def test_only_selected_card_fills_radio_dot(app, config, make_onboarding):
    fake = FakeOnboardingActions()
    win = make_onboarding(fake.actions, first_run=True)

    assert "background: transparent" not in win.mode_cloud_card.radio_dot.styleSheet()
    assert "background: transparent" in win.mode_local_card.radio_dot.styleSheet()

    QTest.mouseClick(win.mode_local_card, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert "background: transparent" in win.mode_cloud_card.radio_dot.styleSheet()
    assert "background: transparent" not in win.mode_local_card.radio_dot.styleSheet()

    win.go_to_step(2)
    app.processEvents()
    lf = win.local_form
    assert "background: transparent" not in lf.card_4b.radio_dot.styleSheet()
    assert "background: transparent" in lf.card_9b.radio_dot.styleSheet()
    QTest.mouseClick(lf.card_9b, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert "background: transparent" in lf.card_4b.radio_dot.styleSheet()
    assert "background: transparent" not in lf.card_9b.radio_dot.styleSheet()


def test_missing_key_cannot_skip_connect_screen(make_onboarding, config):
    win = make_onboarding(FakeOnboardingActions().actions)
    win.next_button.click()
    assert not win.next_button.isEnabled()
    assert not win.step_buttons[3].isEnabled()
    assert not win.step_buttons[4].isEnabled()
    assert not win.finish()
    assert not config.exists()


def test_rerun_keeps_latest_blocked_rules_and_custom_config(make_onboarding):
    cloud = settings.Cloud(address="https://private.example/v1", model="private-slug")
    settings.save(settings.Settings(cloud=cloud))
    win = make_onboarding(FakeOnboardingActions().actions, first_run=False)
    assert win.cloud_form.draft_cloud() == settings.Cloud()
    settings.save(settings.Settings(cloud=cloud, never=Never(apps=("Mail",))))
    win.select_use("local")
    assert win.finish()
    assert settings.load().never.apps == ("Mail",)
    assert settings.load().cloud == cloud


def test_rerun_custom_cloud_preserves_saved_gemini_model_from_cloud_models(make_onboarding):
    cloud = settings.Cloud(address="https://private.example/v1", model="private-slug")
    settings.save(
        settings.Settings(
            cloud=cloud,
            cloud_models=(("gemini", "gemini-3.6-flash"),),
        )
    )
    win = make_onboarding(FakeOnboardingActions().actions, first_run=False)
    assert win.cloud_form.service_combo.currentData() == "gemini"
    assert win.cloud_form.model_combo.currentData() == "gemini-3.6-flash"
    assert win.cloud_form.draft_cloud().model == "gemini-3.6-flash"


def test_external_server_override_disclosed_on_both_screens(make_onboarding, monkeypatch):
    monkeypatch.setenv("JUMPSEAT_SERVER_URL", "https://private.example")
    win = make_onboarding(FakeOnboardingActions().actions)
    for label in (win.local_disclosure, win.local_form.privacy_note):
        assert "JUMPSEAT_SERVER_URL" in label.text()
        assert "Nothing leaves" not in label.text()


def test_switch_to_local_aborts_pending_browser_login(make_onboarding, until):
    fake = FakeOnboardingActions()
    fake.oauth_gate = threading.Event()
    win = make_onboarding(fake.actions)
    win.next_button.click()
    form = win.cloud_form
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    form.oauth_action_button.click()
    until(fake.oauth_started.is_set)
    win.back_button.click()
    win.mode_local_card.click()
    until(fake.oauth_cancelled.is_set)
    assert not form.is_oauth_running()
