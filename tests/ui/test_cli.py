import os
import pty
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from openskydive import cli
from openskydive.types import Event, Outcome, StopToken
from openskydive.ui import doctor, terminal


def test_help_loads_nothing_heavy():
    code = ("import sys, openskydive.cli as c\n"
            "try: c.main(['--help'])\n"
            "except SystemExit: pass\n"
            "assert not {'PySide6', 'numpy', 'httpx', 'transcribe_cpp'} & set(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True)


def test_dry_run_is_accepted_before_and_after_the_command():
    parse = cli.parser().parse_args
    assert parse(["--dry-run", "do", "x"]).dry_run and parse(["do", "x", "--dry-run"]).dry_run
    assert not parse(["do", "x"]).dry_run


def test_approval_mode_starts_at_some():
    parse = cli.parser().parse_args
    assert parse(["do", "x"]).approve == "some"
    assert parse(["do", "x", "--approve", "nothing"]).approve == "nothing"


def test_expected_problems_have_no_traceback(capsys):
    assert cli.main(["listen", "/nowhere.wav"]) == 1
    assert capsys.readouterr().err == "openskydive: There is no file at /nowhere.wav.\n"


def test_do_reports_a_missing_permission(monkeypatch, capsys):
    monkeypatch.setattr("openskydive.app.permission_problem", lambda: "Turn on Terminal.")
    assert cli.main(["do", "open", "Mail"]) == 1
    assert "Turn on Terminal." in capsys.readouterr().err


def test_do_says_which_line_of_the_settings_is_wrong(monkeypatch, capsys, config):
    config.parent.mkdir()
    config.write_text('use = "cloud"\n[cloud]\nmodel = 5\n')
    monkeypatch.setattr("openskydive.app.permission_problem", lambda: "")
    monkeypatch.setattr("openskydive.app.make_desktop", lambda: SimpleNamespace(stop=None))
    monkeypatch.setattr("openskydive.ui.single.acquire", lambda: SimpleNamespace(unlock=lambda: None))
    assert cli.main(["do", "open", "Mail"]) == 1
    assert "openskydive: Line 3 of " in capsys.readouterr().err


def run(script, server=None, watcher=None):
    server = server or SimpleNamespace(start=lambda: "url", stop=lambda: stops.append(1))
    stops = []
    desktop = SimpleNamespace(stop=None)
    watcher = watcher or SimpleNamespace(start=lambda: None, stop=lambda: None)

    def agent(desktop, model, on_event, confirm):
        return SimpleNamespace(run=lambda goal: script(goal, desktop, on_event, confirm))

    outcome = terminal.run("open Mail", desktop=desktop, server=server, make_agent=agent,
                           make_watcher=lambda ptt, takeover: watcher)
    return outcome, stops


def test_do_prints_steps_and_stops_the_server(capsys):
    def script(goal, desktop, on_event, confirm):
        on_event(Event("action", f"Doing {goal}"))
        on_event(Event("highlight", data={"point": (1, 2)}))
        return Outcome("done", "Mail is open")

    outcome, stops = run(script)
    assert stops == [1] and "  Doing open Mail\n" in capsys.readouterr().out
    assert terminal.describe(outcome) == "Done: Mail is open"


def test_watcher_refusal_is_a_readable_error():
    def refuse():
        raise RuntimeError("allow Accessibility")

    with pytest.raises(terminal.UserError, match="Accessibility"):
        run(None, watcher=SimpleNamespace(start=refuse, stop=lambda: None))


@pytest.mark.parametrize("typed, allowed", [("yes\n", True), ("\n", False), ("y\n", False)])
def test_only_the_word_yes_allows(typed, allowed):
    keyboard, screen = pty.openpty()
    with os.fdopen(screen, "r") as stream:
        threading.Timer(0.15, os.write, [keyboard, typed.encode()]).start()
        assert terminal.ask("Send?", StopToken(), timeout=2, stream=stream) is allowed
    os.close(keyboard)


def test_no_answer_and_no_terminal_mean_no():
    keyboard, screen = pty.openpty()
    with os.fdopen(screen, "r") as stream:
        assert terminal.ask("Send?", StopToken(), timeout=0.1, stream=stream) is False
    os.close(keyboard)
    assert terminal.ask("Send?", StopToken(), stream=SimpleNamespace(isatty=lambda: False)) is False


def test_doctor_report_separates_must_fix_from_warnings():
    C = doctor.Check
    text, ready = doctor.report([C("A", True, "fine"), C("B", False, "bad", "Do this", False)])
    assert ready and "warning" in text and "Do this" in text
    text, ready = doctor.report([C("A", False, "gone", "Get it")])
    assert not ready and "FIX" in text


def test_available_memory():
    text = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages free:   100000.\nPages speculative:   1000.\nFile-backed pages:   20000.\n")
    assert doctor.parse_vm_stat(text) == pytest.approx(1.98, abs=0.01)
    assert doctor.parse_vm_stat("nonsense") is None


def test_an_answer_is_printed_apart_from_what_was_done():
    assert terminal.describe(Outcome("done", "", answer="It is\u202e 4.")) == f"{terminal.ONLY_ANSWERED}\nIt is 4."
    assert terminal.describe(Outcome("done", "Clicked “Mail”.", steps=1, answer="a ferry.")) == (
        "Done: Clicked “Mail”.\nAnswer: a ferry.")
