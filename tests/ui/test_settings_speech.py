"""Exercise the local Speech tab through Settings and its SetupActions boundary."""
from __future__ import annotations

import threading
import tomllib

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QProgressBar, QPushButton, QRadioButton

from jumpseat import settings
from jumpseat.ui.doctor import Check
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions
from jumpseat.voice.catalog import DEFAULT_SPEECH_MODEL

OTHER_MODEL = "moonshine-streaming-small"
DEFAULT_NAME = "Parakeet Unified 0.6B"
OTHER_NAME = "Moonshine Small"


class FakeSpeech:
    def __init__(self):
        self.inferred = ("en-GB", "en-US")
        self.memory = self.disk = 10.0
        self.cached = {DEFAULT_SPEECH_MODEL}
        self.downloads: list[str] = []
        self.removals: list[str] = []
        self.finish = threading.Event()
        self.cancelled = threading.Event()

    def actions(self) -> SetupActions:
        return SetupActions(
            has_key=lambda host: False,
            save_key=lambda host, value: None,
            delete_key=lambda host: False,
            test_cloud=lambda cloud: Check("Model", True, "answers"),
            available_memory_gb=lambda: self.memory,
            available_disk_gb=lambda: self.disk,
            infer_speech_languages=lambda: self.inferred,
            speech_model_cached=self.cached.__contains__,
            download_speech_model=self.download,
            remove_speech_model=self.remove,
        )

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

    def open_window(fake, on_applied=None):
        window = SettingsWindow(fake.actions(), on_applied=on_applied)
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


def test_inferred_languages_and_editing_reorder_one_catalog(open_speech, app):
    fake = FakeSpeech()
    fake.inferred = ("en-GB", "fin", "fi_FI")
    window = open_speech(fake)

    assert button(window, "Remove English")
    assert button(window, "Remove Finnish")
    assert model_buttons(window)[0].text() == "Parakeet Ultra"
    assert len(model_buttons(window)) == 8
    assert "Recommended" in labels(window)
    assert "Other Speech models" in labels(window)
    other_heading = next(label for label in visible(window, QLabel)
                         if label.text() == "Other Speech models")
    assert {
        model.text() for model in model_buttons(window)
        if height_in(model, window) < height_in(other_heading, window)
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
    assert model_buttons(window)[0].text() == "Qwen3 1.7B"

    picker.setEditText("zu")
    QTest.keyClick(picker.lineEdit(), Qt.Key.Key_Return)
    app.processEvents()
    assert button(window, "Remove Zulu")
    assert model_buttons(window)[0].text() == "Qwen3 1.7B"
    assert any("Closest matches" in label for label in labels(window))


def test_fit_status_demotes_tight_models_and_updates_while_open(open_speech, until):
    fake = FakeSpeech()
    fake.memory = 1.05
    window = open_speech(fake)
    assert model_buttons(window)[0].text() == OTHER_NAME
    assert "RAM tight · No download needed" in labels(window)
    assert "Not enough RAM · Disk fits" in labels(window)

    fake.memory = 10.0
    fake.disk = 0.3
    until(lambda: model_buttons(window)[0].text() == DEFAULT_NAME, seconds=5)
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
    click(window, "Use Mac languages")
    click(window, "Apply")
    assert "languages" not in tomllib.loads(config.read_text())["speech"]
    click(window, "Remove Finnish")
    click(window, "Remove English")
    click(window, "Apply")
    assert tomllib.loads(config.read_text())["speech"]["languages"] == []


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

    click(window, f"Download {OTHER_NAME}")
    until(lambda: len(fake.downloads) == 2)
    fake.finish.set()
    until(lambda: any(widget.accessibleName() == f"Remove {OTHER_NAME}"
                      for widget in visible(window, QPushButton)))
    click(window, f"Remove {OTHER_NAME}")
    assert fake.removals == [OTHER_MODEL]
    assert fake.cached == {DEFAULT_SPEECH_MODEL}
    assert button(window, f"Download {OTHER_NAME}")
    assert not config.exists()
