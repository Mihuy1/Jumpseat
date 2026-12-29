import signal
import threading
import tomllib
from dataclasses import replace

import pytest
from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest

from jumpseat import app as jumpseat
from jumpseat import settings
from jumpseat.ui import native, single
from jumpseat.ui.doctor import Check
from jumpseat.ui.onboarding import OnboardingWindow
from jumpseat.ui.panel import Panel
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions


def _fake_actions() -> SetupActions:
    return SetupActions(
        has_key=lambda host: False,
        save_key=lambda host, value: None,
        delete_key=lambda host: False,
        test_cloud=lambda cloud: Check("Model", True, "answers"),
        local_model_missing=lambda size: [],
        check_local_server=lambda: Check("Model server", True, "ok"),
        available_memory_gb=lambda: 16.0,
        check_system=lambda: [Check("Accessibility", True, "allowed")],
        open_system_settings=lambda pane: None,
    )


@pytest.fixture
def signals(monkeypatch, tmp_path):
    # app.run imports QSettings at startup. Never read or remove real panel preferences.
    prefs = QtCore.QSettings(str(tmp_path / "panel.ini"), QtCore.QSettings.Format.IniFormat)
    monkeypatch.setattr(QtCore, "QSettings", lambda *_: prefs)
    trays = []
    monkeypatch.setattr("jumpseat.ui.menu.tray", lambda menu: trays.append(menu) or menu)
    names = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = [signal.getsignal(name) for name in names]
    yield trays
    signal.set_wakeup_fd(-1)
    for name, handler in zip(names, before):
        signal.signal(name, handler)


def test_signals_are_not_written_to_a_closed_socket_after_quitting(
        world, app, signals, monkeypatch):
    class Lock:
        def unlock(self):
            self.wakeup = signal.set_wakeup_fd(-1)
            signal.set_wakeup_fd(self.wakeup)

    lock = Lock()
    monkeypatch.setattr(single, "acquire", lambda: lock)
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)
    QTimer.singleShot(0, app.quit)
    assert jumpseat.run(world.controller.parts, setup_actions=_fake_actions()) == 0
    assert lock.wakeup != -1  # still listening while shutting down
    assert signal.set_wakeup_fd(-1) == -1


def test_the_blocked_apps_and_sites_go_from_the_settings_to_the_agent(config, monkeypatch):
    monkeypatch.setattr("jumpseat.model.key.read", lambda host: "k")
    config.parent.mkdir()
    config.write_text('[never]\napps = ["Discord"]\nsites = ["mybank.example"]\n')
    parts = jumpseat.real_parts()
    with pytest.raises(RuntimeError):  # never an agent that doesn't know the list
        parts.agent(None, None, None, None, "some")
    parts.server().start()
    never = parts.agent(None, None, None, None, "some").never
    assert (never.apps, never.sites) == (("Discord",), ("mybank.example",))
    assert never.file == str(config)


def _run_with_callback(app, callback, *, timeout_ms: int = 5000):
    errors: list[BaseException] = []
    finished = False

    def invoke():
        nonlocal finished
        try:
            callback()
            finished = True
        except BaseException as exc:  # noqa: BLE001 - captured and re-raised after app.quit()
            errors.append(exc)
        finally:
            app.quit()

    def on_timeout():
        if not finished and not errors:
            errors.append(TimeoutError(f"Qt event loop callback did not finish within {timeout_ms} ms"))
        app.quit()

    safety = QTimer()
    safety.setSingleShot(True)
    safety.timeout.connect(on_timeout)
    safety.start(timeout_ms)
    QTimer.singleShot(0, invoke)
    return errors, safety


def _assert_no_errors(errors: list[BaseException], safety: QTimer) -> None:
    safety.stop()
    if errors:
        raise errors[0]


def test_first_run_without_config_opens_onboarding_and_unfinished_close_quits(
        world, app, config, signals, monkeypatch):
    class Lock:
        def unlock(self):
            pass

    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)

    before_widgets = set(app.topLevelWidgets())
    seen = {}

    def close_unfinished():
        windows = [
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, OnboardingWindow) and w.isVisible()
        ]
        assert len(windows) == 1
        seen["onboarding"] = windows[0]
        assert world.server.started == 0
        assert signals == []
        assert not config.exists()
        from jumpseat.ui.menu import Menu

        menus = [w for w in app.topLevelWidgets() if w not in before_widgets and isinstance(w, Menu)]
        assert menus
        menus[0].settings.trigger()
        assert not any(isinstance(w, SettingsWindow) for w in set(app.topLevelWidgets()) - before_widgets)
        windows[0].close()

    errors, safety = _run_with_callback(app, close_unfinished)
    code = jumpseat.run(world.controller.parts, setup_actions=_fake_actions())
    _assert_no_errors(errors, safety)
    assert code == 0
    assert "onboarding" in seen
    assert world.server.started == 0
    assert not config.exists()


def test_first_run_finish_writes_config_and_starts_controller(
        world, app, config, signals, monkeypatch, until):
    class Lock:
        def unlock(self):
            pass

    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)

    before_widgets = set(app.topLevelWidgets())

    def complete_and_quit():
        windows = [
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, OnboardingWindow) and w.isVisible()
        ]
        assert len(windows) == 1
        win = windows[0]
        assert not config.exists()
        win.select_use("local")
        assert win.finish()
        assert len(signals) == 1
        assert config.exists()
        until(lambda: world.server.started >= 1)

    errors, safety = _run_with_callback(app, complete_and_quit)
    code = jumpseat.run(world.controller.parts, setup_actions=_fake_actions())
    _assert_no_errors(errors, safety)
    assert code == 0
    assert config.exists()
    assert world.server.started >= 1


@pytest.mark.parametrize("finish_download_in_setup", [False, True])
def test_first_run_uses_the_same_speech_download_after_onboarding(
        world, app, config, signals, monkeypatch, until, finish_download_in_setup):
    class Lock:
        def unlock(self):
            pass

    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)
    before_widgets = set(app.topLevelWidgets())
    started, advance, updated, done = (threading.Event() for _ in range(4))
    downloads, fallback_downloads, loaded = [], [], []
    cached = set()

    def download(model, report, cancel):
        downloads.append(model)
        report(20, 100)
        started.set()
        assert advance.wait(3) and not cancel.is_set()
        report(65, 100)
        updated.set()
        assert done.wait(3) and not cancel.is_set()
        cached.add(model)

    class SpeechModel:
        def __init__(self, speech):
            self.speech = speech

        def load(self):
            loaded.append(self.speech)

    actions = replace(
        _fake_actions(), infer_speech_languages=lambda: ("en", "fi"),
        available_disk_gb=lambda: 10, speech_model_cached=cached.__contains__,
        download_speech_model=download,
    )
    parts = replace(
        world.controller.parts, read_speech=lambda: settings.read_existing().speech,
        download_speech=lambda model, *_: fallback_downloads.append(model),
        transcriber=SpeechModel,
    )

    def check_handoff():
        windows = set(app.topLevelWidgets()) - before_widgets
        win = next(w for w in windows if isinstance(w, OnboardingWindow))
        panel = next(w for w in windows if isinstance(w, Panel))

        def seeing_progress(value):
            return any(bar.isVisible() and bar.value() == value
                       and bar.accessibleName() == "Speech model download progress"
                       for bar in panel.findChildren(QtWidgets.QProgressBar))

        try:
            win.mode_local_card.click()
            for _ in range(3):
                win.next_button.click()
            assert win.current_step() == 4
            until(started.is_set)
            assert world.server.started == 0 and not config.exists()
            if finish_download_in_setup:
                advance.set()
                done.set()
                win.back_button.click()
                until(lambda: any(label.isVisible() and label.text() == "Downloaded"
                                  for label in win.findChildren(QtWidgets.QLabel)))
                win.next_button.click()
            win.next_button.click()
            assert not win.isVisible()
            assert tomllib.loads(config.read_text())["speech"] == {
                "use": "local", "model": "parakeet-ultra",
            }
            if not finish_download_in_setup:
                until(lambda: seeing_progress(20) and world.server.started == 1)
                assert not loaded
                panel.type_button.click()
                QTest.keyClicks(panel.field, "Open Notes")
                QTest.keyClick(panel.field, Qt.Key.Key_Return)
                until(lambda: world.goals == ["Open Notes"])
                advance.set()
                until(lambda: updated.is_set() and seeing_progress(65))
                done.set()
            until(lambda: loaded and not seeing_progress(65))
            assert loaded == [settings.Speech(model="parakeet-ultra")]
            assert downloads == ["parakeet-ultra"] and fallback_downloads == []
        finally:
            advance.set()
            done.set()

    errors, safety = _run_with_callback(app, check_handoff)
    assert jumpseat.run(parts, setup_actions=actions) == 0
    _assert_no_errors(errors, safety)


def test_downloads_from_settings_and_setup_are_handed_to_the_running_app(
        world, app, config, signals, monkeypatch, until):
    class Lock:
        def unlock(self):
            pass

    class SpeechModel:
        def __init__(self, speech):
            self.model = speech.model

        def load(self):
            events.append(("load", self.model))

        def close(self):
            events.append(("close", self.model))

    settings.save(settings.Settings())
    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)
    before_widgets = set(app.topLevelWidgets())
    first, second, third = settings.Speech().model, "moonshine-streaming-small", "parakeet-ultra"
    events, window_downloads, controller_downloads, cached = [], [], [], {first}
    finish = threading.Event()

    def download(model, report, cancel):
        window_downloads.append(model)
        assert finish.wait(3) and not cancel.is_set()
        cached.add(model)

    actions = replace(
        _fake_actions(), infer_speech_languages=lambda: ("en",), available_disk_gb=lambda: 10,
        speech_model_cached=cached.__contains__, download_speech_model=download,
        remove_speech_model=cached.remove,
    )
    parts = replace(
        world.controller.parts, read_speech=lambda: settings.read_existing().speech,
        download_speech=lambda model, *_: controller_downloads.append(model),
        transcriber=SpeechModel,
    )

    def window(kind):
        return next(w for w in set(app.topLevelWidgets()) - before_widgets
                    if isinstance(w, kind) and w.isVisible())

    def choose(parent, name):
        next(radio for radio in parent.findChildren(QtWidgets.QRadioButton)
             if radio.isVisible() and radio.text() == name).click()

    def press(parent, name, click=True):
        button = next(b for b in parent.findChildren(QtWidgets.QPushButton)
                      if b.isVisible() and b.accessibleName() == name)
        if click:
            button.click()
        return button

    def change_models():
        from jumpseat.ui.menu import Menu

        until(lambda: ("load", first) in events)
        next(w for w in set(app.topLevelWidgets()) - before_widgets
             if isinstance(w, Menu)).settings.trigger()
        app.processEvents()
        settings_win = window(SettingsWindow)
        settings_win.select_tab("speech")
        app.processEvents()
        choose(settings_win, "Moonshine Small")
        press(settings_win, "Download Moonshine Small")
        until(lambda: window_downloads == [second])
        settings_win.apply_button.click()
        assert not settings_win.apply_button.isEnabled()
        assert press(settings_win, "Cancel", click=False)  # still shown, though the app has it now
        finish.set()
        until(lambda: ("load", second) in events)
        assert ("close", first) in events

        settings_win.select_tab("system")
        settings_win.system_tab.run_setup_button.click()
        app.processEvents()
        rerun = window(OnboardingWindow)
        rerun.mode_local_card.click()
        rerun.next_button.click()
        rerun.next_button.click()
        choose(rerun, "Parakeet Ultra")
        rerun.next_button.click()
        until(lambda: third in cached)
        rerun.next_button.click()
        until(lambda: ("load", third) in events)
        assert ("close", second) in events
        assert window_downloads == [second, third] and controller_downloads == [first]

    errors, safety = _run_with_callback(app, change_models)
    assert jumpseat.run(parts, setup_actions=actions) == 0
    _assert_no_errors(errors, safety)


def test_existing_config_skips_onboarding_and_settings_can_reenter(
        world, app, config, signals, monkeypatch, until):
    class Lock:
        def unlock(self):
            pass

    settings.save(settings.Settings())
    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)

    before_widgets = set(app.topLevelWidgets())

    def check_and_reenter():
        onboard = [
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, OnboardingWindow) and w.isVisible()
        ]
        assert onboard == []
        until(lambda: world.server.started == 1)

        # Open Settings -> System -> Run setup again…
        settings_wins = [
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, SettingsWindow)
        ]
        assert settings_wins == []
        # Trigger via the tray menu's Settings action.
        from jumpseat.ui.menu import Menu

        menus = [
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, Menu)
        ]
        assert menus
        menus[0].settings.trigger()
        app.processEvents()
        settings_win = next(
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, SettingsWindow)
        )
        settings_win.select_tab("system")
        settings_win.system_tab.run_setup_button.click()
        app.processEvents()

        rerun = [
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, OnboardingWindow) and w.isVisible()
        ]
        assert len(rerun) == 1
        assert not rerun[0].first_run

        # Early close must NOT quit the app and must NOT alter config.
        before = config.read_text(encoding="utf-8")
        rerun[0].close()
        app.processEvents()
        assert config.read_text(encoding="utf-8") == before
        assert not app.closingDown()

        # Re-open and finish -> saves and reloads controller live.
        settings_win.system_tab.run_setup_button.click()
        app.processEvents()
        rerun2 = next(
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, OnboardingWindow) and w.isVisible()
        )
        rerun2.select_use("local")
        assert rerun2.finish()
        until(lambda: world.server.started == 2)
        assert settings.parse(config.read_text(encoding="utf-8")).use == "local"
        assert settings_win.selected_use() == "local"

    errors, safety = _run_with_callback(app, check_and_reenter)
    code = jumpseat.run(world.controller.parts, setup_actions=_fake_actions())
    _assert_no_errors(errors, safety)
    assert code == 0
    assert world.server.started == 2


def test_app_run_loads_saved_approve_and_syncs_menu_and_settings(
    world, app, config, signals, monkeypatch, until
):
    class Lock:
        def unlock(self):
            pass

    settings.save(settings.Settings(approve="nothing"))
    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)

    before_widgets = set(app.topLevelWidgets())

    def verify_wiring():
        until(lambda: world.server.started == 1)
        from jumpseat.ui.menu import Menu

        menus = [
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, Menu)
        ]
        assert menus
        menu = menus[0]
        # Startup picks up saved approve = "nothing".
        assert menu.controller.approve == "nothing"
        assert menu.modes["nothing"].isChecked()

        # Open Settings -> Permissions reflects "nothing".
        menu.settings.trigger()
        app.processEvents()
        settings_win = next(
            w for w in app.topLevelWidgets()
            if w not in before_widgets and isinstance(w, SettingsWindow)
        )
        assert settings_win.permissions_tab.approve_mode() == "nothing"
        assert settings_win.permissions_tab.approval_radios["nothing"].isChecked()

        # Menu switch -> saves "some" to config.toml and syncs Settings live.
        menu.modes["some"].trigger()
        app.processEvents()
        assert menu.controller.approve == "some"
        assert settings.parse(config.read_text(encoding="utf-8")).approve == "some"
        assert settings_win.permissions_tab.approve_mode() == "some"
        assert settings_win.permissions_tab.approval_radios["some"].isChecked()

        # Settings switch -> saves "nothing" to config.toml and syncs controller + menu live.
        settings_win.permissions_tab.approval_radios["nothing"].click()
        app.processEvents()
        assert menu.controller.approve == "nothing"
        assert menu.modes["nothing"].isChecked()
        assert settings.parse(config.read_text(encoding="utf-8")).approve == "nothing"

    errors, safety = _run_with_callback(app, verify_wiring)
    code = jumpseat.run(world.controller.parts, setup_actions=_fake_actions())
    _assert_no_errors(errors, safety)
    assert code == 0


def test_startup_timer_leaves_interactive_windows_active(monkeypatch, app):
    import sys
    from types import SimpleNamespace
    from weakref import WeakSet

    scheduled, policies = [], []
    fake_app = SimpleNamespace(setActivationPolicy_=policies.append)
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(
        NSApplication=SimpleNamespace(sharedApplication=lambda: fake_app)))
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(native, "QGuiApplication", SimpleNamespace(platformName=lambda: "cocoa"))
    monkeypatch.setattr(native, "QTimer", SimpleNamespace(singleShot=lambda _, f: scheduled.append(f)))
    monkeypatch.setattr(native, "_INTERACTIVE", WeakSet())
    window = QtWidgets.QWidget()
    native.after_app()
    native._INTERACTIVE.add(window)
    scheduled.pop()()
    assert policies == [2]
    native.leave_interactive(window)
    assert policies == [2, 1]


def test_app_icon_and_macos_identity_set_jumpseat_name_and_icon(monkeypatch, app):
    import sys
    from types import SimpleNamespace

    from jumpseat.ui import theme

    icon = theme.app_icon()
    assert not icon.isNull()
    png = theme.app_icon_png(128)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")

    info = {"CFBundleName": "Python"}
    proc_names: list[str] = []
    icon_images: list[object] = []

    class FakeMenuItem:
        def __init__(self, title: str, submenu=None):
            self._title = title
            self._submenu = submenu

        def title(self) -> str:
            return self._title

        def setTitle_(self, value: str) -> None:
            self._title = value

        def submenu(self):
            return self._submenu

    class FakeMenu:
        def __init__(self, title: str, items: list[FakeMenuItem]):
            self._title = title
            self._items = items

        def title(self) -> str:
            return self._title

        def setTitle_(self, value: str) -> None:
            self._title = value

        def numberOfItems(self) -> int:
            return len(self._items)

        def itemAtIndex_(self, idx: int) -> FakeMenuItem:
            return self._items[idx]

    quit_item = FakeMenuItem("Quit Python")
    app_submenu = FakeMenu("Python", [quit_item])
    main_menu = FakeMenu("", [FakeMenuItem("Python", app_submenu)])

    fake_ns_app = SimpleNamespace(
        setApplicationIconImage_=icon_images.append,
        mainMenu=lambda: main_menu,
    )
    fake_proc = SimpleNamespace(
        respondsToSelector_=lambda sel: sel == "setProcessName:",
        setProcessName_=proc_names.append,
    )
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(
        NSApplication=SimpleNamespace(sharedApplication=lambda: fake_ns_app),
        NSImage=SimpleNamespace(alloc=lambda: SimpleNamespace(initWithData_=lambda d: ("img", d))),
    ))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(
        NSBundle=SimpleNamespace(mainBundle=lambda: SimpleNamespace(infoDictionary=lambda: info)),
        NSProcessInfo=SimpleNamespace(processInfo=lambda: fake_proc),
        NSData=SimpleNamespace(dataWithBytes_length_=lambda b, n: (b, n)),
    ))
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(native, "QGuiApplication", SimpleNamespace(platformName=lambda: "cocoa"))

    native.apply_app_identity(png)
    assert info["CFBundleName"] == "Jumpseat"
    assert info["CFBundleDisplayName"] == "Jumpseat"
    assert proc_names == ["Jumpseat"]
    assert len(icon_images) == 1
    assert main_menu.itemAtIndex_(0).title() == "Jumpseat"
    assert app_submenu.title() == "Jumpseat"
    assert quit_item.title() == "Quit Jumpseat"


def test_app_run_saves_the_screen_list_chosen_in_the_menu_for_the_next_request(
    world, app, config, monkeypatch, until
):
    class Lock:
        def unlock(self):
            pass

    settings.save(settings.Settings(screen_list="plain"))
    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)
    before_widgets = set(app.topLevelWidgets())

    def verify_wiring():
        until(lambda: world.server.started == 1)
        from jumpseat.ui.menu import Menu

        menu = next(w for w in app.topLevelWidgets() if w not in before_widgets and isinstance(w, Menu))
        until(lambda: menu.controller.state.mode == "ready")
        assert menu.plain_list.isChecked()
        menu.controller.request("one")
        until(lambda: world.goals == ["one"] and menu.controller.state.mode in ("done", "check"))
        assert world.agent.screen_list == "plain"

        menu.plain_list.trigger()
        assert not menu.plain_list.isChecked()
        assert settings.parse(config.read_text(encoding="utf-8")).screen_list == "grouped"
        menu.controller.request("two")
        until(lambda: world.goals == ["one", "two"] and menu.controller.state.mode in ("done", "check"))
        assert world.agent.screen_list == "grouped"

    errors, safety = _run_with_callback(app, verify_wiring)
    code = jumpseat.run(world.controller.parts, setup_actions=_fake_actions())
    _assert_no_errors(errors, safety)
    assert code == 0


def test_app_run_screen_list_save_keeps_hand_edited_settings_and_reports_broken_file(
    world, app, config, monkeypatch, until
):
    class Lock:
        def unlock(self):
            pass

    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        'use = "cloud"\n'
        'approve = "nothing"\n'
        'screen_list = "grouped"\n'
        'remember_seconds = 45\n'
        '[cloud]\n'
        'address = "https://generativelanguage.googleapis.com/v1beta/openai"\n'
        'model = "gemini-3.5-flash-lite"\n'
        'thinking = "high"\n'
        'tier = "custom_tier"\n'
        '[cloud.models]\n'
        'gemini = "gemini-3.6-flash"\n'
        '[local]\n'
        'model = "9b"\n'
        '[speech]\n'
        'use = "local"\n'
        'model = "parakeet-ultra"\n'
        'languages = ["fi"]\n'
        '[never]\n'
        'apps = ["Notes"]\n'
        'sites = ["bank.example"]\n'
        'tab_words = ["Vault"]\n',
        encoding="utf-8",
    )
    before = settings.load()
    monkeypatch.setattr(single, "acquire", lambda: Lock())
    monkeypatch.setattr(native, "before_app", lambda: None)
    monkeypatch.setattr(QtWidgets, "QApplication", lambda argv: app)
    before_widgets = set(app.topLevelWidgets())

    def verify_wiring():
        until(lambda: world.server.started == 1)
        from jumpseat.ui.menu import Menu

        menus = [w for w in app.topLevelWidgets() if w not in before_widgets and isinstance(w, Menu)]
        assert len(menus) == 2
        until(lambda: menus[0].controller.state.mode == "ready")
        menus[0].plain_list.trigger()
        assert menus[0].plain_list.isChecked() and menus[1].plain_list.isChecked()
        after = settings.load()
        assert after.screen_list == "plain"
        assert after == settings.Settings(
            use=before.use,
            cloud=before.cloud,
            never=before.never,
            local=before.local,
            approve=before.approve,
            cloud_models=before.cloud_models,
            speech=before.speech,
            remember_seconds=before.remember_seconds,
            screen_list="plain",
        )

        broken = 'screen_list = "grouped"\nbad = [unclosed\n'
        config.write_text(broken, encoding="utf-8")
        menus[1].plain_list.trigger()
        assert not menus[0].plain_list.isChecked() and not menus[1].plain_list.isChecked()
        assert config.read_text(encoding="utf-8") == broken
        assert menus[0].controller.state.title == "Screen list not saved"
        assert "config.toml" in menus[0].controller.state.detail

    errors, safety = _run_with_callback(app, verify_wiring)
    code = jumpseat.run(world.controller.parts, setup_actions=_fake_actions())
    _assert_no_errors(errors, safety)
    assert code == 0
