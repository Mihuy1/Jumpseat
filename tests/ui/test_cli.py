import os
import pty
import threading
from types import SimpleNamespace

import pytest

from jumpseat import cli
from jumpseat.types import Event, Outcome, StopToken
from jumpseat.ui import terminal


def test_approval_mode_starts_at_some():
    parse = cli.parser().parse_args
    assert parse(["do", "x"]).approve == "some"
    assert parse(["do", "x", "--approve", "nothing"]).approve == "nothing"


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


def test_do_prints_the_result_and_waits_for_automation_before_unlocking(monkeypatch, capsys):
    from jumpseat import app
    from jumpseat.ui import single

    calls = []

    def request_ended():
        assert capsys.readouterr().out == "Done: Opened\n"
        return SimpleNamespace(join=lambda: calls.append("answered"))

    monkeypatch.setattr(app, "permission_problem", lambda: "")
    monkeypatch.setattr(app, "ChosenModel", lambda: None)
    monkeypatch.setattr(app, "make_desktop", lambda: SimpleNamespace(request_ended=request_ended))
    monkeypatch.setattr(single, "acquire", lambda: SimpleNamespace(unlock=lambda: calls.append("unlocked")))
    monkeypatch.setattr(terminal, "run", lambda *_, **_options: Outcome("done", "Opened"))
    assert cli.main(["do", "open it"]) == 0
    assert calls == ["answered", "unlocked"]


@pytest.mark.parametrize("typed, allowed", [("yes\n", True), ("\n", False)])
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


def test_login_and_logout_cli_for_chatgpt_and_openrouter(config, keychain, monkeypatch, capsys):
    from jumpseat.model import key, oauth

    config.parent.mkdir()
    config.write_text('[cloud]\naddress = "https://api.openai.com/v1"\nauth = "chatgpt"\nmodel = "gpt-6-luna"\n')

    fake_session = oauth.ChatGPTSession(
        access_token="secret-access-token",
        refresh_token="secret-refresh-token",
        client_id="oaiapp_1",
        ext_agent_host_id="host-1",
        expires_at=9999999999.0,
    )

    def fake_login_chatgpt(on_url=None):
        if on_url:
            on_url("https://auth.openai.com/api/accounts/authorize?x=1")
        key.store_blob(oauth.CHATGPT_ACCOUNT, fake_session.to_record())
        return fake_session, [("gpt-6-luna", "GPT-6 Luna"), ("gpt-5.4", "GPT-5.4")]

    monkeypatch.setattr(oauth, "login_chatgpt", fake_login_chatgpt)
    monkeypatch.setattr(oauth, "_revoke", lambda session, url: True)
    assert cli.main(["login"]) == 0
    out, err = capsys.readouterr()
    assert "Signed in with ChatGPT" in out and "gpt-6-luna" in out
    assert "secret-access-token" not in out + err

    # `jumpseat key` with auth = "chatgpt" directs the user to `jumpseat login`.
    assert cli.main(["key"]) == 1
    assert "jumpseat login" in capsys.readouterr().err

    assert cli.main(["logout"]) == 0
    assert "Signed out of ChatGPT." in capsys.readouterr().out
    assert cli.main(["logout", "chatgpt"]) == 0
    assert "No ChatGPT sign-in was stored." in capsys.readouterr().out

    # OpenRouter login & logout.
    def fake_login_openrouter(on_url=None):
        if on_url:
            on_url("https://openrouter.ai/auth?x=1")
        key.store("openrouter.ai", "sk-or-v1-abc")
        return "openrouter.ai"

    monkeypatch.setattr(oauth, "login_openrouter", fake_login_openrouter)
    assert cli.main(["login", "openrouter"]) == 0
    out, err = capsys.readouterr()
    assert "Signed in with OpenRouter" in out and "sk-or-v1-abc" not in out + err
    assert key.read("openrouter.ai") == "sk-or-v1-abc"

    assert cli.main(["logout", "openrouter"]) == 0
    assert "Removed the OpenRouter key" in capsys.readouterr().out


@pytest.mark.parametrize("needs_planner", [False, True])
def test_do_starts_planning_model_only_after_deferral(needs_planner):
    calls = []
    server = SimpleNamespace(start=lambda: calls.append("start") or "model", stop=lambda: None)
    watcher = SimpleNamespace(start=lambda: None, stop=lambda: None)

    def agent(desktop, model, on_event, confirm):
        def execute(goal, *, instant_actions=True):
            calls.append((goal, model, instant_actions))
            return Outcome("needs_planner" if needs_planner and model is None else "done", "")
        return SimpleNamespace(run=execute)

    goal = "Öö, avaa Chrome."
    outcome = terminal.run(goal, desktop=SimpleNamespace(), server=server, make_agent=agent,
                           make_watcher=lambda ptt, takeover: watcher)
    assert outcome.status == "done"
    assert calls == [(goal, None, True)] + (["start", (goal, "model", False)] if needs_planner else [])
