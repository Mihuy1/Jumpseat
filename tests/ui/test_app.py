import signal

import pytest
from PySide6 import QtWidgets
from PySide6.QtCore import QTimer

from openskydive import app as openskydive
from openskydive.ui import native, single


@pytest.fixture
def signals():
    names = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = [signal.getsignal(name) for name in names]
    yield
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
    assert openskydive.run(world.controller.parts) == 0
    assert lock.wakeup != -1  # still listening while shutting down
    assert signal.set_wakeup_fd(-1) == -1


def test_the_blocked_apps_and_sites_go_from_the_settings_to_the_agent(config, monkeypatch):
    monkeypatch.setattr("openskydive.model.key.read", lambda host: "k")
    config.parent.mkdir()
    config.write_text('[never]\napps = ["Discord"]\nsites = ["mybank.example"]\n')
    parts = openskydive.real_parts()
    with pytest.raises(RuntimeError):  # never an agent that doesn't know the list
        parts.agent(None, None, None, None, "some")
    parts.server().start()
    never = parts.agent(None, None, None, None, "some").never
    assert (never.apps, never.sites) == (("Discord",), ("mybank.example",))
    assert never.file == str(config)
