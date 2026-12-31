"""Exercise the Speech tab through Settings and its SetupActions boundary."""
from __future__ import annotations

import threading
import tomllib
from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
)

from jumpseat import settings
from jumpseat.ui import theme
from jumpseat.ui.cloud_form import semantic_colors
from jumpseat.ui.doctor import Check
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions
from jumpseat.ui.speech_form import SpeechSelector
from jumpseat.voice.catalog import DEFAULT_SPEECH_MODEL
from jumpseat.voice.download import SpeechDownload

OTHER_MODEL = "moonshine-streaming-small"
DEFAULT_NAME = "Parakeet Unified 0.6B"
OTHER_NAME = "Moonshine Small"
GEMINI_DEFAULT_MODEL = "gemini-transcribe-1"
GEMINI_DEFAULT_NAME = "Gemini Transcribe 1"
GEMINI_LITE_MODEL = "gemini-3.5-flash-lite"
GEMINI_LITE_NAME = "Gemini 3.5 Flash-Lite"
GEMINI_LEGACY_MODEL = "gemini-3.6-flash"


class FakeSpeech:
    def __init__(self):
        self.inferred = ("en-GB", "en-US")
        self.memory = self.disk = 10.0
        self.cached = {DEFAULT_SPEECH_MODEL}
        self.downloads: list[str] = []
        self.removals: list[str] = []
        self.finish = threading.Event()
        self.cancelled = threading.Event()
        self.keys: dict[str, str] = {}
        self.key_writes: list[tuple[str, str]] = []
        self.cloud_tests: list[settings.Speech] = []
        self.cloud_result = Check("Speech model connection", True, "Gemini is reachable")
        self.cloud_release = threading.Event()
        self.cloud_release.set()

    def actions(self) -> SetupActions:
        return SetupActions(
            has_key=self.keys.__contains__,
            save_key=self.save_key,
            delete_key=lambda host: False,
            test_cloud=lambda cloud: Check("Model", True, "answers"),
            available_memory_gb=lambda: self.memory,
            available_disk_gb=lambda: self.disk,
            infer_speech_languages=lambda: self.inferred,
            speech_model_cached=self.cached.__contains__,
            download_speech_model=self.download,
            remove_speech_model=self.remove,
            test_cloud_speech=self.test_cloud_speech,
        )

    def save_key(self, host, value):
        self.key_writes.append((host, value))
        self.keys[host] = value

    def test_cloud_speech(self, speech):
        assert self.keys[settings.GEMINI_HOST]
        self.cloud_tests.append(speech)
        assert self.cloud_release.wait(3.0)
        return self.cloud_result

    def download(self, model, on_progress, cancel):
        self.downloads.append(model)
        on_progress(50_000_000, 200_000_000)
        while not self.finish.wait(0.01):
            if cancel.is_set():
                self.cancelled.set()
                return
        self.cached.add(model)

    def remove(self, model):
        self.removals.append(model)
        self.cached.remove(model)


@pytest.fixture
def open_speech(app, config):
    windows = []

    def open_window(fake, *, actions=None, **options):
        window = SettingsWindow(actions or fake.actions(), **options)
        windows.append(window)
        window.show()
        QTest.mouseClick(window.tabs["speech"], Qt.MouseButton.LeftButton)
        app.processEvents()
        return window

    yield open_window
    for window in windows:
        window.close()


def visible(window, kind):
    return [widget for widget in window.findChildren(kind) if widget.isVisible()]


def button(window, name):
    return next(widget for widget in visible(window, QPushButton)
                if (widget.accessibleName() or widget.text()) == name)


def click(window, name):
    QTest.mouseClick(button(window, name), Qt.MouseButton.LeftButton)


def height_in(widget, window):
    return widget.mapTo(window, widget.rect().topLeft()).y()


def model_buttons(window):
    return sorted(visible(window, QRadioButton), key=lambda radio: height_in(radio, window))


def labels(window):
    return [label.text() for label in visible(window, QLabel)]


def control(window, kind, accessible_name):
    return next(widget for widget in visible(window, kind)
                if widget.accessibleName() == accessible_name)


def test_cloud_speech_reuses_gemini_key_and_preserves_agent_settings(open_speech, until, config):
    fake = FakeSpeech()
    fake.keys[settings.GEMINI_HOST] = "saved-gemini-key"
    settings.save(settings.Settings(
        use="local",
        local=settings.Local("9b"),
        cloud=settings.Cloud(address=settings.OPENAI_ADDRESS, model="gpt-example"),
        speech=settings.Speech(languages=("en", "fi")),
    ))
    original = tomllib.loads(config.read_text())
    applied = []
    window = open_speech(fake, on_applied=lambda: applied.append(settings.read_existing().speech))
    colors = semantic_colors(theme.current())

    assert button(window, "Local").isChecked()
    assert not window.test_button.isVisible()
    local_languages_y = height_in(
        next(label for label in visible(window, QLabel) if label.text() == "Spoken languages"),
        window,
    )
    local_picker_y = height_in(control(window, QComboBox, "Add language"), window)
    assert model_buttons(window)

    click(window, "Cloud")
    assert button(window, "Cloud").isChecked()
    assert window.test_button.isVisible()
    assert window.test_button.text() == "Test connection"
    cloud_languages_y = height_in(
        next(label for label in visible(window, QLabel) if label.text() == "Spoken languages"),
        window,
    )
    cloud_picker_y = height_in(control(window, QComboBox, "Add language"), window)
    assert cloud_languages_y == local_languages_y
    assert cloud_picker_y == local_picker_y
    assert not any("spoken audio" in label.lower() and "sent to Google Gemini" in label
                   for label in labels(window))
    assert any("Saved in macOS Keychain" in label for label in labels(window))
    assert not any(
        field.accessibleName() == "Gemini API key" for field in visible(window, QLineEdit)
    )
    assert fake.cloud_tests == []

    # Cloud model cards mirror Local: Recommended + Other Speech models (incl. Other model…).
    assert not any(
        combo.accessibleName() == "Gemini Speech model" for combo in visible(window, QComboBox)
    )
    radios = model_buttons(window)
    assert [radio.text() for radio in radios] == [
        GEMINI_DEFAULT_NAME, GEMINI_LITE_NAME, "Other model…",
    ]
    assert radios[0].isChecked()
    recommended_heading = next(label for label in visible(window, QLabel)
                               if label.text() == "Recommended")
    other_heading = next(label for label in visible(window, QLabel)
                         if label.text() == "Other Speech models")
    assert height_in(recommended_heading, window) < height_in(radios[0], window)
    assert height_in(radios[0], window) < height_in(other_heading, window)
    assert height_in(other_heading, window) < height_in(radios[1], window)
    assert height_in(radios[1], window) < height_in(radios[2], window)
    ratings = {bar.accessibleName(): (bar.value(), bar.maximum())
               for bar in visible(window, QProgressBar)}
    assert ratings[f"{GEMINI_DEFAULT_NAME} Speed"] == (5, 5)
    assert ratings[f"{GEMINI_DEFAULT_NAME} Accuracy"] == (5, 5)
    assert ratings[f"{GEMINI_LITE_NAME} Speed"] == (4, 5)
    assert ratings[f"{GEMINI_LITE_NAME} Accuracy"] == (4, 5)

    # Clicking anywhere on a Cloud card selects it.
    lite_card = radios[1].parentWidget()
    lite_summary = next(label for label in lite_card.findChildren(QLabel)
                        if "Lower cost" in label.text())
    QTest.mouseClick(lite_summary, Qt.MouseButton.LeftButton)
    assert radios[1].isChecked()

    click(window, "Remove English")
    fake.cloud_release.clear()
    QTest.mouseClick(window.test_button, Qt.MouseButton.LeftButton)
    try:
        assert not window.test_button.isEnabled()
        assert window.test_status.text() == "Checking…"
        assert theme.css(theme.current().muted) in window.test_status.styleSheet()
        until(lambda: bool(fake.cloud_tests))
    finally:
        fake.cloud_release.set()
    until(lambda: window.test_status.text() == "Gemini is reachable")
    assert colors["ok"] in window.test_status.styleSheet()
    draft = settings.Speech("cloud", GEMINI_LITE_MODEL, ("fi",))
    assert fake.cloud_tests == [draft]
    assert not fake.key_writes

    click(window, "Apply")
    written = tomllib.loads(config.read_text())
    assert written == {
        **original, "speech": {"use": "cloud", "model": GEMINI_LITE_MODEL, "languages": ["fi"]},
    }
    assert applied == [draft]
    assert "Current" in [label.text() for label in lite_card.findChildren(QLabel)]

    reopened = open_speech(fake)
    assert button(reopened, "Cloud").isChecked()
    reopened_radios = model_buttons(reopened)
    assert [radio.text() for radio in reopened_radios if radio.isChecked()] == [GEMINI_LITE_NAME]
    reopened_lite_card = reopened_radios[1].parentWidget()
    current_label = next(label for label in reopened_lite_card.findChildren(QLabel)
                         if label.text() == "Current")
    assert current_label.objectName() == "speechCurrent"
    assert not button(reopened, "Apply").isEnabled()
    click(reopened, "Local")
    assert not reopened.test_button.isVisible()
    assert model_buttons(reopened)
    assert button(reopened, "Remove Finnish")
    click(reopened, "Cloud")
    assert reopened.test_button.isVisible()
    assert not button(reopened, "Apply").isEnabled()
    click(reopened, "Local")
    click(reopened, "Apply")
    assert settings.read_existing().speech.use == "local"


def test_save_and_test_gemini_key_inline_with_custom_speech_model(open_speech, until, config):
    fake = FakeSpeech()
    fake.keys["api.openai.com"] = "unrelated-key"
    fake.cloud_result = Check(
        "Speech model connection", False, "Unavailable", "Gemini rejected the key.",
    )
    window = open_speech(fake)
    click(window, "Cloud")
    assert window.test_button.isVisible()
    assert not window.test_button.isEnabled()
    key_input = control(window, QLineEdit, "Gemini API key")
    assert key_input.echoMode() == QLineEdit.EchoMode.Password
    secret = "new-gemini-key"
    key_input.setText(secret)
    click(window, "Save key")
    assert fake.key_writes == [(settings.GEMINI_HOST, secret)]
    assert key_input.text() == ""
    assert window.test_button.isEnabled()

    other_radio = next(radio for radio in model_buttons(window) if radio.text() == "Other model…")
    other_radio.click()
    custom = control(window, QLineEdit, "Gemini Speech model ID")
    until(lambda: not custom.visibleRegion().isEmpty())  # scrolled to, though the card is last
    for invalid in ("", "bad model name", "models/../bad", "https://example.com/model"):
        custom.setText(invalid)
        assert not window.test_button.isEnabled()
        assert not button(window, "Apply").isEnabled()
    assert any("Enter a Gemini Speech model ID" in label for label in labels(window))
    assert fake.cloud_tests == [] and not config.exists()

    custom.setText("  models/gemini-example  ")
    assert button(window, "Apply").isEnabled()
    QTest.mouseClick(window.test_button, Qt.MouseButton.LeftButton)
    until(lambda: window.test_status.text() == "Gemini rejected the key.")
    assert theme.css(theme.current().accent) in window.test_status.styleSheet()
    assert fake.cloud_tests == [settings.Speech("cloud", "models/gemini-example")]
    fake.cloud_result = Check("Speech model connection", True, "Gemini is reachable")
    QTest.mouseClick(window.test_button, Qt.MouseButton.LeftButton)
    until(lambda: window.test_status.text() == "Gemini is reachable")
    assert semantic_colors(theme.current())["ok"] in window.test_status.styleSheet()
    click(window, "Apply")
    assert secret not in config.read_text()
    assert tomllib.loads(config.read_text())["speech"] == {
        "use": "cloud", "model": "models/gemini-example",
    }

    reopened = open_speech(fake)
    assert button(reopened, "Cloud").isChecked()
    reopened_other = next(radio for radio in model_buttons(reopened) if radio.text() == "Other model…")
    assert reopened_other.isChecked()
    assert control(reopened, QLineEdit, "Gemini Speech model ID").text() == "models/gemini-example"
    assert not button(reopened, "Apply").isEnabled()


def test_applying_during_a_connection_test_says_so_and_then_shows_the_result(open_speech, until, config):
    fake = FakeSpeech()
    fake.keys[settings.GEMINI_HOST] = "saved-gemini-key"
    fake.cloud_release.clear()
    window = open_speech(fake)
    click(window, "Cloud")
    click(window, "Test connection")
    try:
        click(window, "Apply")
        assert settings.read_existing().speech.model == GEMINI_DEFAULT_MODEL
        assert window.test_status.text() == "Applied"
    finally:
        fake.cloud_release.set()
    until(lambda: window.test_status.text() == "Gemini is reachable")


def test_loading_legacy_cloud_speech_model_selects_other_model_card(open_speech):
    fake = FakeSpeech()
    fake.keys[settings.GEMINI_HOST] = "saved-gemini-key"
    settings.save(settings.Settings(speech=settings.Speech("cloud", GEMINI_LEGACY_MODEL)))
    window = open_speech(fake)
    assert button(window, "Cloud").isChecked()
    other_radio = next(radio for radio in model_buttons(window) if radio.text() == "Other model…")
    assert other_radio.isChecked()
    assert control(window, QLineEdit, "Gemini Speech model ID").text() == GEMINI_LEGACY_MODEL
    assert "Current" in [label.text() for label in other_radio.parentWidget().findChildren(QLabel)]


def test_inferred_languages_and_editing_reorder_one_catalog(open_speech, app):
    fake = FakeSpeech()
    fake.inferred = ("en-GB", "fin", "fi_FI")
    window = open_speech(fake)

    assert button(window, "Remove English")
    assert button(window, "Remove Finnish")
    assert model_buttons(window)[0].text() == DEFAULT_NAME
    assert model_buttons(window)[0].isChecked()
    assert "Current · Downloaded" in labels(window)
    assert model_buttons(window)[1].text() == "Parakeet Ultra"
    assert len(model_buttons(window)) == 8
    assert "Recommended" in labels(window)
    assert "Other Speech models" in labels(window)
    other_heading = next(label for label in visible(window, QLabel)
                         if label.text() == "Other Speech models")
    assert {
        model.text() for model in model_buttons(window)
        if model.text() != DEFAULT_NAME and height_in(model, window) < height_in(other_heading, window)
    } == {"Parakeet Ultra", "Qwen3 0.6B", "Qwen3 1.7B", "Whisper Large v3 Turbo"}
    assert {"English only · 731.4 MB", "25 European languages · 740.4 MB"} <= set(labels(window))
    assert "Speed and Accuracy ratings are approximate." in labels(window)
    ratings = {bar.accessibleName(): (bar.value(), bar.maximum())
               for bar in visible(window, QProgressBar)}
    assert ratings[f"{DEFAULT_NAME} Speed"] == (5, 5)
    assert ratings[f"{DEFAULT_NAME} Accuracy"] == (4, 5)
    assert not any("Q8_0" in label or "Q5_K_M" in label or "HF_TOKEN" in label
                   for label in labels(window))

    click(window, "Remove Finnish")
    app.processEvents()
    assert model_buttons(window)[0].text() == DEFAULT_NAME
    picker = next(combo for combo in visible(window, QComboBox)
                  if combo.accessibleName() == "Add language")
    picker.setEditText("Japanese")
    QTest.keyClick(picker.lineEdit(), Qt.Key.Key_Return)
    app.processEvents()
    assert button(window, "Remove Japanese")
    assert model_buttons(window)[1].text() == "Qwen3 1.7B"

    picker.setEditText("zu")
    QTest.keyClick(picker.lineEdit(), Qt.Key.Key_Return)
    app.processEvents()
    assert button(window, "Remove Zulu")
    assert model_buttons(window)[1].text() == "Qwen3 1.7B"
    assert any("Closest matches" in label for label in labels(window))


def test_fit_status_demotes_tight_models_and_updates_while_open(open_speech, until):
    fake = FakeSpeech()
    fake.memory = 1.05
    window = open_speech(fake)
    assert model_buttons(window)[0].text() == DEFAULT_NAME
    assert model_buttons(window)[1].text() == OTHER_NAME
    assert "RAM tight · No download needed" in labels(window)
    assert "Not enough RAM · Disk fits" in labels(window)

    fake.memory = 10.0
    fake.disk = 0.3
    until(lambda: "RAM fits · No download needed" in labels(window), seconds=5)
    assert "RAM fits · No download needed" in labels(window)
    assert "RAM fits · Not enough disk space" in labels(window)


def test_apply_preserves_model_tab_and_distinguishes_inferred_and_explicit_languages(
    open_speech, config, app
):
    fake = FakeSpeech()
    fake.inferred = ("en-GB", "fi-FI")
    fake.cached.add(OTHER_MODEL)
    original_cloud = settings.Cloud(model="gemini-from-config")
    settings.save(settings.Settings(cloud=original_cloud, approve="nothing"))
    applied = []
    window = open_speech(fake, on_applied=lambda: applied.append(settings.read_existing().speech))
    assert not window.apply_button.isEnabled()

    # Even an unsaved change on the Model tab must not be written by Speech Apply.
    QTest.mouseClick(window.tabs["model"], Qt.MouseButton.LeftButton)
    window.use_local_button.click()
    QTest.mouseClick(window.tabs["speech"], Qt.MouseButton.LeftButton)
    app.processEvents()
    moonshine = next(radio for radio in model_buttons(window) if radio.text() == OTHER_NAME)
    QTest.mouseClick(
        moonshine, Qt.MouseButton.LeftButton, pos=QPoint(8, moonshine.height() // 2),
    )
    click(window, "Apply")
    configured = tomllib.loads(config.read_text())
    assert configured["speech"] == {"use": "local", "model": OTHER_MODEL}
    assert settings.read_existing().cloud == original_cloud
    assert settings.read_existing().use == "cloud"
    assert settings.read_existing().approve == "nothing"

    click(window, "Remove Finnish")
    click(window, "Apply")
    assert tomllib.loads(config.read_text())["speech"]["languages"] == ["en"]
    assert applied == [
        settings.Speech(model=OTHER_MODEL), settings.Speech(model=OTHER_MODEL, languages=("en",)),
    ]

    window.reload_from_disk()
    app.processEvents()
    assert button(window, "Remove English")
    assert not any(
        widget.accessibleName() == "Remove Finnish" for widget in visible(window, QPushButton)
    )
    assert all(widget.text() != "Use Mac languages" for widget in window.findChildren(QPushButton))
    click(window, "Remove English")
    assert button(window, "Remove Finnish")
    assert button(window, "Remove English")
    click(window, "Apply")
    assert "languages" not in tomllib.loads(config.read_text())["speech"]


def test_card_click_changes_draft_and_apply_moves_current_model(open_speech, app):
    fake = FakeSpeech()
    fake.inferred = ("en", "fi", "ru")
    fake.cached.add(OTHER_MODEL)
    window = open_speech(fake)
    moonshine = next(radio for radio in model_buttons(window) if radio.text() == OTHER_NAME)
    scroll = window.speech_form.findChild(QScrollArea)
    scroll.ensureWidgetVisible(moonshine)
    assert scroll.verticalScrollBar().value() > 0
    card = moonshine.parentWidget()
    detail = next(label for label in card.findChildren(QLabel) if "RAM" in label.text())
    QTest.mouseClick(detail, Qt.MouseButton.LeftButton)
    assert moonshine.isChecked()
    assert model_buttons(window)[0].text() == DEFAULT_NAME
    click(window, "Apply")
    app.processEvents()
    assert scroll.verticalScrollBar().value() == 0
    assert model_buttons(window)[0] is moonshine
    assert len({radio.text() for radio in model_buttons(window)}) == 8
    assert "Current · Downloaded" in [label.text() for label in card.findChildren(QLabel)]


def test_inline_download_cancel_retry_and_remove(open_speech, until, config):
    fake = FakeSpeech()
    window = open_speech(fake)
    assert not any(widget.accessibleName() == f"Remove {DEFAULT_NAME}"
                   for widget in visible(window, QPushButton))
    click(window, f"Download {OTHER_NAME}")
    until(lambda: "50.0 MB / 200.0 MB" in labels(window))
    progress = next(bar for bar in visible(window, QProgressBar)
                    if bar.accessibleName() == f"{OTHER_NAME} download progress")
    assert progress.value() == 25
    assert window.tabs["model"].isEnabled()
    click(window, "Cancel")
    until(fake.cancelled.is_set)
    until(lambda: "Download cancelled." in labels(window))
    assert OTHER_MODEL not in fake.cached
    assert not config.exists()

    fake.cancelled.clear()
    click(window, f"Download {OTHER_NAME}")
    until(lambda: len(fake.downloads) == 2)
    QTest.keyClick(window, Qt.Key.Key_Escape)
    until(lambda: fake.cancelled.is_set() and "Download cancelled." in labels(window))
    assert window.isVisible()

    click(window, f"Download {OTHER_NAME}")
    until(lambda: len(fake.downloads) == 3)
    fake.finish.set()
    until(lambda: any(widget.accessibleName() == f"Remove {OTHER_NAME}"
                      for widget in visible(window, QPushButton)))
    click(window, f"Remove {OTHER_NAME}")
    assert fake.removals == [OTHER_MODEL]
    assert fake.cached == {DEFAULT_SPEECH_MODEL}
    assert button(window, f"Download {OTHER_NAME}")
    assert not config.exists()


def test_a_download_of_the_app_is_shown_and_cancelled_instead_of_started_again(open_speech, until):
    fake = FakeSpeech()
    job = SpeechDownload(OTHER_MODEL)
    threading.Thread(target=job.run, args=(fake.download, lambda *_: None), daemon=True).start()
    window = open_speech(fake, app_speech_download=lambda: job)
    until(lambda: "50.0 MB / 200.0 MB" in labels(window))
    click(window, "Cancel")
    until(lambda: fake.cancelled.is_set() and "Download cancelled." in labels(window))
    assert fake.downloads == [OTHER_MODEL]
    assert button(window, f"Download {OTHER_NAME}").isEnabled()


def test_failing_mac_services_show_plain_messages(open_speech, until, config):
    def broken(*_):
        raise OSError("/private/path secret-detail")

    fake = FakeSpeech()
    fake.cached.add(OTHER_MODEL)
    actions = replace(
        fake.actions(), available_memory_gb=broken, remove_speech_model=broken,
        save_key=broken, test_cloud_speech=broken,
    )
    window = open_speech(fake, actions=actions)
    assert any(label.startswith("RAM fit unknown") for label in labels(window))
    click(window, f"Remove {OTHER_NAME}")
    assert "Could not remove the cached Speech model. Try again." in labels(window)
    assert button(window, f"Remove {OTHER_NAME}")

    click(window, "Cloud")
    control(window, QLineEdit, "Gemini API key").setText("secret-detail")
    click(window, "Save key")
    assert "Could not save the Gemini API key in macOS Keychain." in labels(window)
    assert not window.test_button.isEnabled()
    assert not any("secret-detail" in label for label in labels(window))

    fake.keys[settings.GEMINI_HOST] = "saved-gemini-key"
    window.reload_from_disk()
    click(window, "Cloud")
    QTest.mouseClick(window.test_button, Qt.MouseButton.LeftButton)
    until(lambda: window.test_status.text() == "Could not test the Gemini connection.")
    assert window.test_button.isEnabled()
    assert not any("secret-detail" in label for label in labels(window))


def test_one_unreadable_model_is_logged_once(app, caplog):
    def cached(model):
        if model == DEFAULT_SPEECH_MODEL:
            raise PermissionError
        return False

    selector = SpeechSelector(replace(FakeSpeech().actions(), speech_model_cached=cached))
    for _ in range(3):
        selector.refresh_status()
    assert len(caplog.records) == 1
    assert "PermissionError" in caplog.text


@pytest.mark.parametrize("on_disk", [
    '[speech]\nmodel = "parakeet-ultra"\n',  # changed by hand while the window is open
    '[speech\n',  # broken by hand
])
def test_apply_does_not_overwrite_a_config_changed_behind_its_back(open_speech, config, on_disk):
    applied = []
    window = open_speech(FakeSpeech(), on_applied=lambda: applied.append(True))
    next(radio for radio in model_buttons(window) if radio.text() == OTHER_NAME).click()
    config.parent.mkdir(exist_ok=True)
    config.write_text(on_disk)
    click(window, "Apply")
    assert config.read_text() == on_disk and not applied
    assert window.test_status.text() and window.test_status.text() != "Applied"


def test_a_gemini_key_saved_on_the_speech_tab_counts_for_the_model_tab(open_speech, config, app):
    settings.save(settings.Settings())  # the main model is Gemini too
    fake = FakeSpeech()
    window = open_speech(fake)
    QTest.mouseClick(window.tabs["model"], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert not window.apply_button.isEnabled()

    QTest.mouseClick(window.tabs["speech"], Qt.MouseButton.LeftButton)
    app.processEvents()
    click(window, "Cloud")
    control(window, QLineEdit, "Gemini API key").setText("new-gemini-key")
    click(window, "Save key")
    QTest.mouseClick(window.tabs["model"], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert window.apply_button.isEnabled()  # so that the running model picks up the key
