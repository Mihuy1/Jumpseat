"""Tests for Application Support run logs, the history reader, and menu bar recent requests."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from PySide6.QtGui import QGuiApplication

from openskydive import app as openskydive
from openskydive.agent.trace import Trace, runs_dir
from openskydive.types import Outcome
from openskydive.ui.history import RecentRequest, read_recent
from openskydive.ui.menu import Menu


def _write_trace(folder: Path, name: str, records: list[dict]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    return path


def _submenu_action(menu: Menu, index: int, label: str):
    submenu = menu.recent_actions[index].menu()
    assert submenu is not None
    for action in submenu.actions():
        if action.text() == label:
            return action
    raise AssertionError(f"Action {label!r} not found in {[a.text() for a in submenu.actions()]}")


def _submenu_texts(menu: Menu, index: int) -> list[str]:
    submenu = menu.recent_actions[index].menu()
    assert submenu is not None
    return [a.text() for a in submenu.actions() if not a.isSeparator()]


def test_runs_dir_defaults_to_application_support_on_macos(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENSKYDIVE_RUNS", raising=False)
    monkeypatch.setattr("openskydive.agent.trace.sys.platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    expected = tmp_path / "Library" / "Application Support" / "OpenSkydive" / "runs"
    assert runs_dir() == expected
    trace = Trace(runs_dir())
    trace.write("request", request="open Safari")
    trace.close()
    assert trace.path is not None and trace.path.parent == expected
    assert trace.path.exists()


def test_runs_dir_honours_env_override(tmp_path, monkeypatch):
    custom = tmp_path / "custom-runs"
    monkeypatch.setenv("OPENSKYDIVE_RUNS", str(custom))
    assert runs_dir() == custom
    trace = Trace(runs_dir())
    trace.write("request", request="open Notes")
    trace.close()
    assert trace.path is not None and trace.path.parent == custom
    assert trace.path.exists()


def test_history_reader_orders_newest_first_and_omits_concealed(runs):
    _write_trace(
        runs,
        "20261225-100000-000001",
        [
            {"t": 0.0, "kind": "request", "request": "Archive invoice from Tom"},
            {"t": 0.5, "kind": "action", "action": "Opened Mail"},
            {"t": 1.0, "kind": "action", "action": "Clicked Archive"},
            {"t": 1.5, "kind": "outcome", "status": "done", "message": "Archived.", "answer": ""},
        ],
    )
    _write_trace(
        runs,
        "20261225-100500-000001",
        [
            {"t": 0.0, "kind": "concealed"},
            {"t": 0.2, "kind": "outcome", "status": "done"},
        ],
    )
    _write_trace(
        runs,
        "20261225-100600-000001",
        [
            {"t": 0.0, "kind": "request", "request": "Type my bank password"},
            {"t": 0.1, "kind": "concealed"},
        ],
    )
    _write_trace(
        runs,
        "20261225-101000-000001",
        [
            {"t": 0.0, "kind": "request", "request": "Weather in Helsinki"},
            {"t": 0.4, "kind": "action", "action": "Clicked New Tab"},
            {
                "t": 1.2,
                "kind": "outcome",
                "status": "done",
                "message": "Looked up weather.",
                "answer": "Drizzle, high of 6°C, 60% rain.",
            },
        ],
    )
    entries = read_recent(runs, limit=5)
    assert [e.request for e in entries] == ["Weather in Helsinki", "Archive invoice from Tom"]
    assert entries[0].timestamp == datetime(2026, 12, 25, 10, 10, 0, 1)
    assert entries[0].status == "done"
    assert entries[0].actions == ("Clicked New Tab",)
    assert entries[0].answer == "Drizzle, high of 6°C, 60% rain."
    assert entries[0].log_path == runs / "20261225-101000-000001.jsonl"
    assert entries[1].answer == ""
    assert entries[1].actions == ("Opened Mail", "Clicked Archive")


def test_history_reader_covers_all_statuses_and_sanitizes(runs):
    traces = [
        (
            "20261225-110000-000001",
            "Close all tabs except Mail",
            "unverified",
            "Docs had unsaved changes.",
            "",
            ["Closed 4 tabs"],
        ),
        (
            "20261225-110100-000001",
            "Open broken page",
            "failed",
            "The page didn’t load.",
            "",
            ["Opened URL"],
        ),
        (
            "20261225-110200-000001",
            "Scroll down to hours",
            "stopped",
            "You pressed Esc.",
            "",
            ["Scrolled down"],
        ),
        (
            "20261225-110300-000001",
            "Delete old draft",
            "refused",
            "Blocked window.",
            "",
            [],
        ),
        (
            "20261225-110400-000001",
            "Check inbox\u202e\nfor \x00Tom & Jerry",
            "done",
            "",
            "Line one\nLine two\u202e & more",
            ["Read \u202e<b>Mail</b>\x00"],
        ),
        (
            "20261225-105000-000001",
            "Older sixth request",
            "done",
            "",
            "",
            [],
        ),
    ]
    for name, req, status, msg, answer, actions in traces:
        recs = [{"t": 0.0, "kind": "request", "request": req}]
        recs.extend({"t": 0.1 * (i + 1), "kind": "action", "action": a} for i, a in enumerate(actions))
        recs.append({"t": 1.0, "kind": "outcome", "status": status, "message": msg, "answer": answer})
        _write_trace(runs, name, recs)

    # Write a corrupt file and an empty file; neither should crash the reader.
    (runs / "20261225-110500-000001.jsonl").write_text("{not valid json\n", encoding="utf-8")
    (runs / "20261225-110600-000001.jsonl").write_text("", encoding="utf-8")

    entries = read_recent(runs, limit=5)
    assert len(entries) == 5
    assert [e.status for e in entries] == ["done", "refused", "stopped", "failed", "unverified"]
    assert "\u202e" not in entries[0].request and "\x00" not in entries[0].request
    assert entries[0].request == "Check inbox for Tom & Jerry"
    assert "\u202e" not in entries[0].answer
    assert entries[0].answer == "Line one\nLine two & more"
    assert entries[0].actions == ("Read <b>Mail</b>",)


def test_menu_shows_recent_submenus_copies_answer_and_opens_logs(ready, runs, monkeypatch):
    _write_trace(
        runs,
        "20261225-120000-000001",
        [
            {"t": 0.0, "kind": "request", "request": "Archive invoice from Tom"},
            {"t": 0.3, "kind": "action", "action": "Opened Mail"},
            {"t": 0.8, "kind": "outcome", "status": "done", "message": "Done.", "answer": ""},
        ],
    )
    _write_trace(
        runs,
        "20261225-120100-000001",
        [
            {"t": 0.0, "kind": "concealed"},
        ],
    )
    _write_trace(
        runs,
        "20261225-120200-000001",
        [
            {"t": 0.0, "kind": "request", "request": "Weather in Helsinki & Espoo"},
            {"t": 0.2, "kind": "action", "action": "Clicked “New Tab”"},
            {
                "t": 0.5,
                "kind": "action",
                "action": "Searched \u202eweather & rain",
            },
            {
                "t": 1.0,
                "kind": "outcome",
                "status": "done",
                "message": "Found forecast.",
                "answer": "Drizzle, high of 6°C, 60% rain.",
            },
        ],
    )
    # Also write 4 more older traces to verify the 5-item cap.
    for i in range(4):
        _write_trace(
            runs,
            f"20261225-110{i}00-000001",
            [
                {"t": 0.0, "kind": "request", "request": f"Older task {i}"},
                {"t": 0.5, "kind": "outcome", "status": "unverified", "message": "Check it.", "answer": ""},
            ],
        )

    opened_files, opened_folders = [], []
    monkeypatch.setattr("openskydive.ui.native.open_text", opened_files.append)
    monkeypatch.setattr("openskydive.ui.native.open_folder", opened_folders.append)

    menu = Menu(ready.controller, lambda: None)
    assert len(menu.recent_actions) == 5
    # Ampersands are escaped so Qt never swallows them as mnemonics.
    assert "Helsinki && Espoo" in menu.recent_actions[0].text()
    assert menu.recent_actions[1].text() == "Archive invoice from Tom"

    # Answered request has disabled summary rows, Copy answer, Run again…, and Open log.
    answered_texts = _submenu_texts(menu, 0)
    assert any("Searched weather && rain" in t for t in answered_texts)
    assert any("Answer: Drizzle, high of 6°C, 60% rain." in t for t in answered_texts)
    assert "Copy answer" in answered_texts
    assert "Run again…" in answered_texts
    assert "Open log" in answered_texts

    # Unanswered request omits Copy answer.
    unanswered_texts = _submenu_texts(menu, 1)
    assert "Copy answer" not in unanswered_texts
    assert "Run again…" in unanswered_texts
    assert "Open log" in unanswered_texts

    # Summary rows are disabled.
    submenu = menu.recent_actions[0].menu()
    action_rows = [a for a in submenu.actions() if a.text() == "Clicked “New Tab”"]
    assert action_rows and not action_rows[0].isEnabled()

    # Copy answer writes the full answer to the clipboard.
    copied = []
    monkeypatch.setattr(QGuiApplication.clipboard(), "setText", copied.append)
    _submenu_action(menu, 0, "Copy answer").trigger()
    assert copied == ["Drizzle, high of 6°C, 60% rain."]

    # Open log opens that specific JSONL file; Open logs folder opens runs dir.
    _submenu_action(menu, 0, "Open log").trigger()
    assert opened_files == [runs / "20261225-120200-000001.jsonl"]
    menu.open_logs.trigger()
    assert opened_folders == [runs]


def test_run_again_prefills_panel_without_submitting(ready, runs, monkeypatch):
    _write_trace(
        runs,
        "20261225-120500-000001",
        [
            {"t": 0.0, "kind": "request", "request": "Open Safari and check weather"},
            {"t": 0.4, "kind": "outcome", "status": "done", "message": "Done.", "answer": ""},
        ],
    )
    panel, ring, drawing = openskydive.connect(ready.controller)
    panel.menu = Menu(ready.controller, lambda: None)
    tray_menu = Menu(ready.controller, lambda: None)
    try:
        assert ready.goals == []
        _submenu_action(panel.menu, 0, "Run again…").trigger()
        assert ready.controller.state.typing is True
        assert panel.field.text() == "Open Safari and check weather"
        assert ready.goals == []  # never auto-submitted
        ready.controller.open_typing("Check 📬")
        assert panel.field.text() == "Check 📬"
        assert panel.field.cursorPosition() == 8  # Qt indexes UTF-16 code units.

        # Triggering Run again… on a different request while typing updates the field too.
        _write_trace(
            runs,
            "20261225-120600-000001",
            [
                {"t": 0.0, "kind": "request", "request": "Check Mail inbox"},
                {"t": 0.4, "kind": "outcome", "status": "done", "message": "Done.", "answer": ""},
            ],
        )
        tray_menu.refresh_recent()
        _submenu_action(tray_menu, 0, "Run again…").trigger()
        assert panel.field.text() == "Check Mail inbox"
        assert ready.goals == []
    finally:
        panel.close()
        ring.clear()
        drawing.close()


def test_both_menus_refresh_when_a_request_finishes(ready, runs, until):
    panel, ring, drawing = openskydive.connect(ready.controller)
    panel.menu = Menu(ready.controller, lambda: None)
    tray_menu = Menu(ready.controller, lambda: None)
    try:
        assert panel.menu.recent_actions == []
        assert tray_menu.recent_actions == []

        def script(desktop, on_event, confirm):
            trace = Trace(runs)
            trace.write("request", request="Find my flight confirmation")
            trace.write("action", action="Searched Mail")
            trace.write("outcome", status="done", message="Done.", answer="Gate 12 at 08:30.")
            trace.close()
            return Outcome("done", "Done.", answer="Gate 12 at 08:30.")

        ready.script = script
        ready.controller.request("Find my flight confirmation")
        until(lambda: ready.mode == "done")

        assert [a.text() for a in panel.menu.recent_actions] == ["Find my flight confirmation"]
        assert [a.text() for a in tray_menu.recent_actions] == ["Find my flight confirmation"]
        assert "Copy answer" in _submenu_texts(tray_menu, 0)
        assert isinstance(tray_menu.recent_actions[0].data(), RecentRequest)
    finally:
        panel.close()
        ring.clear()
        drawing.close()


def test_concealed_only_runs_look_empty_in_menu(ready, runs):
    _write_trace(runs, "20261225-121000-000001", [{"t": 0.0, "kind": "concealed"}])
    menu = Menu(ready.controller, lambda: None)
    assert menu.recent_actions == []
    assert any("No recent requests" in a.text() for a in menu.actions())


def test_long_answer_copies_full_text_and_many_actions_summarize(ready, runs, monkeypatch):
    long_answer = "Forecast details: " + ("rain expected in the evening; " * 5).strip()
    assert len(long_answer) > 100
    records = [{"t": 0.0, "kind": "request", "request": "Detailed forecast for Helsinki all weekend"}]
    for i in range(7):
        records.append({"t": 0.1 * (i + 1), "kind": "action", "action": f"Action {i + 1}"})
    records.append({"t": 1.0, "kind": "outcome", "status": "done", "message": "", "answer": long_answer})
    _write_trace(runs, "20261225-122000-000001", records)

    menu = Menu(ready.controller, lambda: None)
    texts = _submenu_texts(menu, 0)
    assert "… 2 more actions" in texts
    answer_rows = [t for t in texts if t.startswith("Answer: ")]
    assert len(answer_rows) == 1 and answer_rows[0].endswith("…")

    copied = []
    monkeypatch.setattr(QGuiApplication.clipboard(), "setText", copied.append)
    _submenu_action(menu, 0, "Copy answer").trigger()
    assert copied == [long_answer]


def test_run_again_disabled_while_running_and_about_to_show_refreshes(ready, runs, until):
    _write_trace(
        runs,
        "20261225-122500-000001",
        [
            {"t": 0.0, "kind": "request", "request": "First request"},
            {"t": 0.4, "kind": "outcome", "status": "done", "message": "", "answer": ""},
        ],
    )
    menu = Menu(ready.controller, lambda: None)
    assert _submenu_action(menu, 0, "Run again…").isEnabled()

    # External trace written after menu init shows up on aboutToShow.
    _write_trace(
        runs,
        "20261225-122600-000001",
        [
            {"t": 0.0, "kind": "request", "request": "External CLI request"},
            {"t": 0.4, "kind": "outcome", "status": "done", "message": "", "answer": ""},
        ],
    )
    menu.aboutToShow.emit()
    assert [a.text() for a in menu.recent_actions] == ["External CLI request", "First request"]

    def hold(desktop, on_event, confirm):
        desktop.stop.wait(1)

    ready.script = hold
    ready.controller.request("busy task")
    assert not _submenu_action(menu, 0, "Run again…").isEnabled()
    ready.controller.stop_clicked()
    until(lambda: ready.mode == "stopped")
    assert _submenu_action(menu, 0, "Run again…").isEnabled()


def test_open_folder_creates_missing_directory_and_launches_open(tmp_path, monkeypatch):
    from openskydive.ui import native

    calls = []
    monkeypatch.setattr(native.subprocess, "Popen", calls.append)
    folder = tmp_path / "missing" / "runs"
    native.open_folder(folder)
    assert folder.is_dir()
    assert calls == [["open", str(folder)]]


def test_history_module_has_no_qt_dependency():
    from openskydive.ui import history

    source = Path(history.__file__).read_text(encoding="utf-8")
    assert "PySide6" not in source


def test_docs_mention_application_support_runs_and_menu_items():
    root = Path(__file__).resolve().parents[2]
    readme = (root / "README.md").read_text(encoding="utf-8")
    ui_doc = (root / "docs" / "ui.md").read_text(encoding="utf-8")
    contracts = (root / "docs" / "contracts.md").read_text(encoding="utf-8")
    expected_path = "~/Library/Application Support/OpenSkydive/runs"
    assert expected_path in readme
    assert expected_path in ui_doc
    assert expected_path in contracts
    assert "Recent requests" in ui_doc
    assert "Open logs folder" in ui_doc
    assert "Run again" in ui_doc
    assert "Copy answer" in ui_doc



def test_history_waits_for_outcome_and_skips_links(runs, tmp_path):
    trace = Trace(runs)
    trace.write("request", request="May still be concealed")
    assert read_recent(runs) == []
    trace.conceal()
    trace.close()
    external = _write_trace(tmp_path, "outside", [
        {"kind": "request", "request": "External"},
        {"kind": "outcome", "status": "done"},
    ])
    (runs / "link.jsonl").symlink_to(external)
    assert read_recent(runs) == []


def test_empty_menu_releases_old_placeholder(ready):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QAction

    menu = Menu(ready.controller, lambda: None)
    for _ in range(5):
        menu.aboutToShow.emit()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert len([a for a in menu.findChildren(QAction) if a.text() == "No recent requests"]) == 1
