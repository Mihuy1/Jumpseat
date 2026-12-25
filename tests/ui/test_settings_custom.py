"""Offscreen QTest tests for Custom (OpenAI-compatible) cloud service in Settings (#5)."""
from __future__ import annotations

import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit

from openskydive import settings
from openskydive.model import key
from openskydive.ui.cloud_form import CUSTOM_LABEL, CUSTOM_SERVICE, CloudModelForm
from openskydive.ui.doctor import Check
from openskydive.ui.settings_window import SettingsWindow
from openskydive.ui.setup_actions import SetupActions


class FakeActions:
    """In-memory SetupActions seam with optional real fake-keychain backing."""

    def __init__(self, *, use_keychain: bool = False):
        self.keys: dict[str, str] = {}
        self.test_calls: list[settings.Cloud] = []
        self.test_result = Check("Model", True, "custom endpoint answers")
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
        from openskydive.model.client import ModelError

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

    def create(actions: SetupActions, *, on_applied=None):
        win = SettingsWindow(actions, on_applied=on_applied)
        win.show()
        app.processEvents()
        windows.append(win)
        return win

    yield create
    for win in windows:
        win.close()


def _select_custom(form: CloudModelForm) -> None:
    idx = form.service_combo.findData(CUSTOM_SERVICE)
    assert idx >= 0, "Custom (OpenAI-compatible)… option missing from service_combo"
    form.service_combo.setCurrentIndex(idx)


def test_allow_custom_false_hides_custom_option_and_ignores_custom_config(app):
    fake = FakeActions()
    form = CloudModelForm(fake.actions, allow_custom=False, show_advanced=True)
    form.show()
    app.processEvents()
    try:
        items = [form.service_combo.itemData(i) for i in range(form.service_combo.count())]
        assert CUSTOM_SERVICE not in items
        assert items == ["gemini", "openai", "openrouter", "cerebras"]
        assert form.custom_url_row.isHidden()

        # Loading a custom address when allow_custom=False falls back to Gemini.
        form.load_cloud(settings.Cloud(address="https://custom.example/v1", model="my-model"))
        assert form.service_combo.currentData() == "gemini"
        assert form.custom_url_row.isHidden()
        assert form.custom_model_input.isHidden()
    finally:
        form.close()


def test_settings_service_combo_has_separated_custom_option_and_toggles_fields(make_window):
    fake = FakeActions()
    win = make_window(fake.actions)
    form = win.model_form

    count = form.service_combo.count()
    assert form.service_combo.itemData(count - 1) == CUSTOM_SERVICE
    assert form.service_combo.itemText(count - 1) == CUSTOM_LABEL
    # Visually separated from the 4 named services (separator item immediately before Custom).
    assert form.service_combo.itemData(count - 2) is None
    assert form.service_combo.itemText(count - 2) == ""
    assert form.custom_url_row.isHidden()
    assert form.custom_model_input.isHidden()
    assert not form.model_combo.isHidden()

    # Select Custom: URL, free-text model, and trust warning show; combo & tier hide.
    _select_custom(form)
    assert not form.custom_url_row.isHidden()
    assert not form.custom_model_input.isHidden()
    assert not form.custom_trust_warning.isHidden()
    assert form.model_combo.isHidden()
    assert form.other_box.isHidden()
    assert form.tier_row.isHidden()

    # Trust warning explicitly names Request, Current window, and screenshots.
    warning = form.custom_trust_warning.text()
    assert "Request" in warning
    assert "Current window" in warning
    assert "screenshots" in warning.lower()

    # Switching back to Gemini hides custom widgets and restores tested model picker + tier.
    form.service_combo.setCurrentIndex(form.service_combo.findData("gemini"))
    assert form.custom_url_row.isHidden()
    assert form.custom_model_input.isHidden()
    assert not form.model_combo.isHidden()
    assert not form.tier_row.isHidden()


def test_loads_existing_custom_config_and_recognizes_named_service_trailing_slash(
    keychain, config, make_window
):
    custom_url = "https://llm.internal:8443/v1"
    key.store("llm.internal:8443", "sk-custom-8443")
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        f'address = "{custom_url}"\n'
        'model = "vision-llama-3"\n'
        'thinking = "low"\n'
        'tier = ""\n',
        encoding="utf-8",
    )
    fake = FakeActions(use_keychain=True)
    win = make_window(fake.actions)
    form = win.model_form

    assert form.service_combo.currentData() == CUSTOM_SERVICE
    assert not form.custom_url_row.isHidden()
    assert not form.custom_model_input.isHidden()
    assert not form.custom_trust_warning.isHidden()
    assert form.custom_url_input.text() == custom_url
    assert form.custom_model_input.text() == "vision-llama-3"
    assert form.thinking_combo.currentData() == "low"
    assert "llm.internal:8443" in form.custom_trust_warning.text()
    assert "Saved in macOS Keychain for llm.internal:8443" in form.key_status.text()
    assert form.add_key_button.text() == "Replace key…"
    assert not form.remove_key_button.isHidden()
    assert not win.apply_button.isEnabled()  # unchanged from disk

    # Trailing slash on a named service must still select that named service, not Custom.
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        'address = "https://api.openai.com/v1/"\n'
        'model = "gpt-5.4-mini"\n'
        'thinking = "low"\n',
        encoding="utf-8",
    )
    win.reload_from_disk()
    assert form.service_combo.currentData() == "openai"
    assert form.custom_url_row.isHidden()


@pytest.mark.parametrize(
    "bad_url, expected_fragment",
    [
        ("", "Base URL"),
        ("http://example.com/v1", "https://"),
        ("http://127.0.0.1.example.com/v1", "https://"),
        ("ftp://example.com/v1", "Base URL"),
        ("https://user:pw@example.com/v1", "Base URL"),
        ("https://example.com:99999/v1", "Base URL"),
        ("https://example.com:0/v1", "Base URL"),
        ("not-a-url", "Base URL"),
    ],
)
def test_invalid_custom_urls_show_error_and_disable_apply_test_and_key(
    make_window, bad_url, expected_fragment
):
    fake = FakeActions()
    win = make_window(fake.actions)
    form = win.model_form

    _select_custom(form)
    form.custom_model_input.setText("my-vision-model")
    form.custom_url_input.setText(bad_url)

    assert not form.custom_url_error.isHidden()
    assert expected_fragment.lower() in form.custom_url_error.text().lower()
    assert form.validation_error()
    assert not form.custom_trust_warning.isHidden()  # always visible in Custom mode
    assert "Request" in form.custom_trust_warning.text()
    assert "Current window" in form.custom_trust_warning.text()
    assert not win.apply_button.isEnabled()
    assert not win.test_button.isEnabled()
    assert not form.add_key_button.isEnabled()


@pytest.mark.parametrize(
    "good_url, expected_host",
    [
        ("https://api.example.com/v1", "api.example.com"),
        ("https://api.example.com:8443/v1", "api.example.com:8443"),
        ("http://localhost:8000/v1", "localhost:8000"),
        ("http://127.0.0.1:11434/v1", "127.0.0.1:11434"),
        ("http://[::1]:8080/v1", "[::1]:8080"),
    ],
)
def test_valid_https_and_loopback_urls_accepted(make_window, good_url, expected_host):
    fake = FakeActions()
    win = make_window(fake.actions)
    form = win.model_form

    _select_custom(form)
    form.custom_url_input.setText(good_url)
    form.custom_model_input.setText("my-vision-model")

    assert form.custom_url_error.isHidden()
    assert not form.validation_error()
    assert expected_host in form.custom_trust_warning.text()
    assert expected_host in form.key_status.text()
    assert form.add_key_button.isEnabled()
    assert win.apply_button.isEnabled()
    assert win.test_button.isEnabled()


@pytest.mark.parametrize("bad_model", ["", "   ", "model with spaces", "bad\tmodel"])
def test_invalid_custom_model_shows_error_and_disables_apply_and_test(make_window, bad_model):
    fake = FakeActions()
    win = make_window(fake.actions)
    form = win.model_form

    _select_custom(form)
    form.custom_url_input.setText("https://api.example.com/v1")
    form.custom_model_input.setText(bad_model)

    assert form.custom_url_error.isHidden()
    assert form.validation_error()
    assert not form.validation_label.isHidden()
    assert not win.apply_button.isEnabled()
    assert not win.test_button.isEnabled()


def test_per_host_and_port_keychain_isolation(keychain, config, app, make_window):
    key.store("generativelanguage.googleapis.com", "gemini-key")
    key.store("api.openai.com", "openai-key")
    key.store("openrouter.ai", "openrouter-key")
    key.store("api.cerebras.ai", "cerebras-key")

    fake = FakeActions(use_keychain=True)
    win = make_window(fake.actions)
    form = win.model_form

    _select_custom(form)
    endpoints = [
        ("https://llm.example.com:8443/v1", "llm.example.com:8443", "custom-key-8443"),
        ("https://llm.example.com:9443/v1", "llm.example.com:9443", "custom-key-9443"),
        ("http://localhost:11434/v1", "localhost:11434", "local-key-11434"),
        ("http://[::1]:8080/v1", "[::1]:8080", "ipv6-key-8080"),
    ]
    for url, host, secret in endpoints:
        form.custom_url_input.setText(url)
        assert "No key saved" in form.key_status.text()
        assert host in form.key_status.text()

        QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
        assert not form.key_editor.isHidden()
        assert form.key_input.echoMode() == QLineEdit.EchoMode.Password
        form.key_input.setText(secret)
        QTest.mouseClick(form.save_key_button, Qt.MouseButton.LeftButton)

        assert form.key_editor.isHidden()
        assert key.read(host) == secret
        assert f"Saved in macOS Keychain for {host}" in form.key_status.text()

    # Editing Base URL cancels an open inline key editor so secrets cannot land on the wrong host.
    QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
    form.key_input.setText("should-be-cleared")
    form.custom_url_input.setText("https://other.example.com/v1")
    app.processEvents()
    assert form.key_editor.isHidden()
    assert key.has("other.example.com") is False

    # All 4 named service keys remain untouched, and each custom host[:port] has its own key.
    assert key.read("generativelanguage.googleapis.com") == "gemini-key"
    assert key.read("api.openai.com") == "openai-key"
    assert key.read("openrouter.ai") == "openrouter-key"
    assert key.read("api.cerebras.ai") == "cerebras-key"
    for _, host, secret in endpoints:
        assert key.read(host) == secret

    # Apply saves config.toml without writing any secret.
    form.custom_url_input.setText("https://llm.example.com:8443/v1")
    form.custom_model_input.setText("my-vision-model")
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    written = config.read_text(encoding="utf-8")
    for secret in ("gemini-key", "openai-key", "openrouter-key", "cerebras-key",
                   "custom-key-8443", "custom-key-9443", "local-key-11434", "ipv6-key-8080"):
        assert secret not in written


def test_custom_test_connection_and_apply_live_reload_and_clears_chatgpt_auth(
    world, keychain, config, until, make_window
):
    # Seed an OpenAI ChatGPT config to verify switching to Custom clears auth = "chatgpt".
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        'address = "https://api.openai.com/v1"\n'
        'model = "gpt-5.4-mini"\n'
        'thinking = "low"\n'
        'auth = "chatgpt"\n',
        encoding="utf-8",
    )

    reloaded = threading.Event()
    started = [0]

    def fake_start():
        started[0] += 1
        if started[0] >= 2:
            reloaded.set()
        return f"model-{started[0]}"

    world.server.start = fake_start
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem == "")
    assert started[0] == 1

    fake = FakeActions(use_keychain=True)
    fake.test_gate = threading.Event()
    fake.test_result = Check("Model", True, "my-vision at 127.0.0.1:11434 answers")
    win = make_window(fake.actions, on_applied=world.controller.reload_model)
    form = win.model_form

    assert form.service_combo.currentData() == "openai"

    _select_custom(form)
    form.custom_url_input.setText("http://127.0.0.1:11434/v1")
    form.custom_model_input.setText("my-vision")
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("none"))
    assert form.draft_cloud().auth == ""
    assert form.draft_cloud().tier == ""

    # Save key for loopback host:port.
    QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
    form.key_input.setText("local-token")
    QTest.mouseClick(form.save_key_button, Qt.MouseButton.LeftButton)
    assert key.read("127.0.0.1:11434") == "local-token"

    # Test connection runs asynchronously against the custom draft.
    QTest.mouseClick(win.test_button, Qt.MouseButton.LeftButton)
    assert not win.test_button.isEnabled()
    assert "Checking" in win.test_status.text()
    fake.test_gate.set()
    until(lambda: win.test_button.isEnabled())
    assert "answers" in win.test_status.text()
    assert fake.test_calls[0] == settings.Cloud(
        address="http://127.0.0.1:11434/v1",
        model="my-vision",
        thinking="none",
        tier="",
        auth="",
    )

    # Apply saves canonical TOML without auth="chatgpt" and triggers live reload.
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    until(reloaded.is_set)
    assert started[0] == 2
    assert world.controller._model == "model-2"
    assert not win.apply_button.isEnabled()

    text = config.read_text(encoding="utf-8")
    assert "local-token" not in text
    parsed = settings.parse(text)
    assert parsed.cloud == settings.Cloud(
        address="http://127.0.0.1:11434/v1",
        model="my-vision",
        thinking="none",
        tier="",
        auth="",
    )
    assert parsed.cloud.host == "127.0.0.1:11434"


@pytest.mark.parametrize("address", [
    "http://127.999.0.1", "http://127.0.0.2", "https://[:::]", "https://a..example",
    "https://-bad.example", "https://api.openai.com/v1",
])
def test_custom_invalid_or_named_address_does_not_expose_keys(address, make_window):
    fake = FakeActions()
    fake.keys["api.openai.com"] = "named"
    win = make_window(fake.actions)
    form = win.model_form
    _select_custom(form)
    form.custom_url_input.setText(address)
    form.custom_model_input.setText("test")
    assert form.validation_error()
    assert not form.add_key_button.isEnabled()
    assert not win.test_button.isEnabled()
    assert not win.apply_button.isEnabled()


def test_custom_path_on_named_host_uses_separate_account(keychain, make_window):
    from openskydive.model.client import Model

    key.store("api.openai.com", "named")
    win = make_window(FakeActions(use_keychain=True).actions)
    form = win.model_form
    _select_custom(form)
    form.custom_url_input.setText("https://api.openai.com/V1")
    form.custom_model_input.setText("special")
    assert "No key" in form.key_status.text()
    form.add_key_button.click()
    form.key_input.setText("custom")
    form.save_key_button.click()
    win.apply_button.click()
    cloud = settings.load().cloud
    assert settings.service_for_address(cloud.address) is None
    assert key.read(cloud.key_account) == "custom"
    assert key.read(cloud.host) == "named"
    assert Model.open_cloud(cloud).host == cloud.host


def test_local_apply_ignores_partial_cloud_draft(make_window):
    original = settings.Cloud(model="unlisted")
    settings.save(settings.Settings(cloud=original))
    win = make_window(FakeActions().actions)
    _select_custom(win.model_form)
    win.model_form.custom_url_input.setText("http://unfinished")
    win.use_local_button.click()
    win.apply_button.click()
    assert settings.load().use == "local"
    assert settings.load().cloud == original


def test_custom_url_warning_and_hints_do_not_clip_at_default_settings_size(app, make_window):
    win = make_window(FakeActions().actions)
    form = win.model_form
    app.processEvents()
    assert form.model_hint.height() >= form.model_hint.heightForWidth(form.model_hint.width())
    _select_custom(form)
    form.custom_url_input.setText("https://example.invalid/v1")
    app.processEvents()
    warn = form.custom_trust_warning
    hint = form.custom_url_hint
    assert warn.height() >= warn.heightForWidth(warn.width())
    assert hint.height() >= hint.heightForWidth(hint.width())
