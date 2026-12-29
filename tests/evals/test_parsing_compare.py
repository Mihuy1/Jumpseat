"""Tests for evals.real.parsing_compare (issue #56): invented windows and fake models only."""
from __future__ import annotations

import itertools
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals.real import ax_snapshot, listbench, parsing_compare
from jumpseat import listing
from jumpseat.agent import prompt, special
from jumpseat.desktop import grouping, plain
from jumpseat.desktop.macos_tree import Node, close_buttons, read_tree
from jumpseat.model import key
from jumpseat.settings import Cloud
from jumpseat.types import Address, Kind, Observation, Rect


def _rect(x: float = 0, y: float = 0, w: float = 200, h: float = 30) -> Rect:
    return Rect(x, y, w, h)


def _make_window(
    *,
    name: str = "sample",
    window_title: str = "Alex's Workspace - Example",
    url: str = "https://example.test/jordan/notes",
    dialog: str = "",
    current: str = "",
    note_value: str | None = "Buy sourdough starter for Jordan tomorrow",
    extra_kids: list[Node] | None = None,
    address: str = "WEBSITE",
    app: str = "Browser",
    app_id: str = "com.example.browser",
    where: str = "Scrolled to top",
) -> tuple[dict, dict[str, int]]:
    """Build an invented saved window dict in parsing.py's format, plus named tree numbers."""
    home_link = Node("AXLink", _rect(0, 0, 100, 25), _rect(0, 0, 100, 25), title="Home", href="https://example.test/home", web=True)
    save_btn = Node("AXButton", _rect(0, 40, 100, 25), _rect(0, 40, 100, 25), title="Save draft", web=True)
    delete_btn = Node("AXButton", _rect(120, 40, 100, 25), _rect(120, 40, 100, 25), title="Delete Jordan draft", web=True)
    nav = Node("AXGroup", _rect(0, 0, 400, 40), _rect(0, 0, 400, 40), subrole="AXLandmarkNavigation", web=True, kids=[home_link])
    note_field = Node(
        "AXTextArea", _rect(0, 80, 300, 100), _rect(0, 80, 300, 100),
        title="Note body", editable=True, value=note_value, web=True,
    )
    main = Node(
        "AXGroup", _rect(0, 40, 400, 200), _rect(0, 40, 400, 200),
        subrole="AXLandmarkMain", web=True, kids=[save_btn, delete_btn, note_field, *(extra_kids or [])],
    )
    page = Node("AXWebArea", _rect(0, 0, 400, 300), _rect(0, 0, 400, 300), title=window_title, web=True, kids=[nav, main])
    win = Node("AXWindow", _rect(0, 0, 400, 300), _rect(0, 0, 400, 300), title=window_title, kids=[page])

    # Use raw serialization for note_field value so we can test editable note content directly,
    # since ax_snapshot.encode blanks editable values during capture.
    numbers = itertools.count(1)
    encoded = ax_snapshot.encode(win, numbers)
    all_nodes = [n for n in win.walk()]
    by_id = {id(n): i for i, n in enumerate(all_nodes, 1)}
    ids = {
        "window": by_id[id(win)],
        "page": by_id[id(page)],
        "home": by_id[id(home_link)],
        "save": by_id[id(save_btn)],
        "delete": by_id[id(delete_btn)],
        "note": by_id[id(note_field)],
    }

    def restore_value(raw: dict) -> None:
        if raw["node"] == ids["note"]:
            raw["value"] = note_value
        for kid in raw["kids"]:
            restore_value(kid)

    restore_value(encoded)

    if not current:
        current = f"Window: {window_title}\n1 button \"Delete Jordan draft\"\ntext \"Contact jordan@example.org\"\n"

    data = {
        "app": app,
        "app_id": app_id,
        "window": window_title,
        "url": url,
        "dialog": dialog,
        "address": address,
        "truncated": False,
        "usable": [0, 0, 400, 300],
        "where": where,
        "current": current,
        "roots": [encoded],
    }
    return data, ids


def _write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _runs_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    runs = tmp_path / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(parsing_compare, "ROOT", tmp_path)
    monkeypatch.setattr(parsing_compare, "RUNS", runs)
    return runs


def _fake_http(replies_fn):
    state = SimpleNamespace(requests=[], lock=threading.Lock())

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with state.lock:
                state.requests.append(body)
                index = len(state.requests) - 1
            status, payload, headers = replies_fn(body, index)
            data = payload if isinstance(payload, bytes) else payload.encode("utf-8")
            self.send_response(status)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    state.httpd = httpd
    state.host = f"127.0.0.1:{httpd.server_port}"
    state.url = f"http://{state.host}"
    state.close = lambda: (httpd.shutdown(), httpd.server_close())
    return state


def _chat_reply(tool_call: dict, *, prompt_tokens: int = 120, out_tokens: int = 30, complete: bool = False) -> tuple[int, str, dict]:
    content = json.dumps({"thought": "test", "tool_call": tool_call, "request_complete": complete})
    body = {
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "model": "gemini-3.8-flash",
        "usage": {"prompt_tokens": prompt_tokens, "total_tokens": prompt_tokens + out_tokens},
    }
    return 200, json.dumps(body), {"Content-Type": "application/json"}


# --- 1. Both lists, prompt and actions come from the app's own code ---


def test_screen_builds_both_lists_and_prompt_with_app_code(tmp_path):
    data, ids = _make_window(note_value="Meet Jordan at 14:00")
    win_path = _write_json(tmp_path / "sample.json", data)
    screen = parsing_compare.Screen.load(win_path)

    # Recompute Grouped list directly as MacDesktop.observe does.
    g_roots = [ax_snapshot.decode(r) for r in data["roots"]]
    usable = Rect(*data["usable"])
    address = Address[data["address"]]
    g_elements, g_shortened, g_where = read_tree(g_roots, usable, unnamed=True)
    g_areas = grouping.group(g_roots, g_elements, g_where)
    g_elements = [*g_elements, *close_buttons(g_elements, g_where, browser=address is not Address.NONE)]
    expected_grouped_obs = Observation(
        data["app"], data["app_id"], data["window"], g_elements, url=data["url"],
        address=address, dialog=data["dialog"], shortened=g_shortened, areas=g_areas,
    )
    expected_grouped = listing.describe(expected_grouped_obs, more=listing.MORE)

    # Recompute Plain list directly through desktop/plain.py and listing.describe.
    p_roots = [ax_snapshot.decode(r) for r in data["roots"]]
    p_read = plain.read(p_roots, usable, browser=address is not Address.NONE)
    expected_plain_obs = Observation(
        data["app"], data["app_id"], data["window"], p_read.elements, url=data["url"],
        address=address, dialog=data["dialog"], shortened=p_read.shortened,
        areas=p_read.areas, outline=p_read.outline,
    )
    expected_plain = listing.describe(expected_plain_obs, more=listing.MORE)

    assert screen.listing("grouped").text == expected_grouped.text
    assert screen.listing("grouped").ids == expected_grouped.ids
    assert screen.listing("plain").text == expected_plain.text
    assert screen.listing("plain").ids == expected_plain.ids

    # Cloud prompt and tool schema match the app's own builders.
    msgs, tools = screen.request_payload("plain", "Open the note")
    seen = prompt.observation(expected_plain_obs, expected_plain.text, where=data["where"], cloud=True)
    assert msgs == prompt.messages("Open the note", [], seen, cloud=True)
    expected_tools = prompt.schema(
        expected_plain.ids,
        sliders=frozenset(e.id for e in expected_plain_obs.elements if e.role == "slider" and e.id in expected_plain.ids),
        cloud=True,
        specialized=special.offered(expected_plain_obs, expected_plain.ids),
        targets=special.targets(expected_plain_obs, expected_plain.ids),
    )
    assert tools == expected_tools
    assert screen.tree_to_ids("plain")[ids["delete"]]


def test_screen_maps_click_and_type_actions_to_tree_numbers(tmp_path):
    data, ids = _make_window(note_value="Remember Tuesday")
    screen = parsing_compare.Screen.load(_write_json(tmp_path / "sample.json", data))

    note_elem_id = screen.tree_to_ids("plain")[ids["note"]][0]
    save_elem_id = screen.tree_to_ids("plain")[ids["save"]][0]

    raw_click = json.dumps({
        "thought": "clicking save",
        "tool_call": {"tool_name": "click", "element": "Save draft", "id": save_elem_id},
        "request_complete": True,
    })
    action = prompt.parse(raw_click, cloud=True)
    assert action.kind == Kind.CLICK
    assert screen.picked_tree("plain", action) == ids["save"]

    raw_type = json.dumps({
        "thought": "typing into note",
        "tool_call": {"tool_name": "type_in_field", "id": note_elem_id, "existing": "add", "text": " hi", "submit": False},
        "request_complete": True,
    })
    type_action = prompt.parse(raw_type, cloud=True)
    assert screen.picked_tree("plain", type_action) == ids["note"]


def test_the_right_link_with_a_tool_that_was_not_offered_is_right_but_not_done(tmp_path):
    data, ids = _make_window()
    data["truncated"] = True  # then the app offers no `open_link` and tells the model to click
    screen = parsing_compare.Screen.load(_write_json(tmp_path / "sample.json", data))
    link = screen.tree_to_ids("plain")[ids["home"]][0]
    action = prompt.parse(json.dumps({"thought": "", "tool_call": {
        "tool_name": "open_link", "element": "Home", "id": link}, "request_complete": True}), cloud=True)
    assert screen.picked_tree("plain", action) == ids["home"]
    assert screen.corrected_tree("plain", action) == 0


def test_screen_includes_app_beyond_text_from_saved_current(tmp_path):
    current = (
        "1 button \"Save draft\"\n"
        "## below, not on screen\n"
        "text \"Later paragraph below the fold\"\n"
    )
    data, _ = _make_window(current=current)
    screen = parsing_compare.Screen.load(_write_json(tmp_path / "sample.json", data))
    for form in ("grouped", "plain"):
        msgs, _ = screen.request_payload(form, "What is below?")
        assert "## below, not on screen" in msgs[-1]["content"]
        assert "Later paragraph below the fold" in msgs[-1]["content"]


# --- 2. Several task files at once, luna flag, and question tasks ---


def test_load_tasks_multiple_files_luna_filter_and_questions(tmp_path):
    t1 = _write_json(tmp_path / "actions.json", [
        {"screen": "s1", "request": "Click save", "right": [4], "luna": True},
        {"screen": "s1", "request": "Click delete", "right": [5]},
    ])
    t2 = _write_json(tmp_path / "questions.json", [
        {"screen": "s1", "request": "What does the note say?", "answer": ["sourdough", "tomorrow"], "luna": True},
    ])

    all_tasks = parsing_compare.load_tasks([t1, t2])
    assert len(all_tasks) == 3
    assert [t.kind for t in all_tasks] == ["action", "action", "question"]

    luna_tasks = parsing_compare.load_tasks([t1, t2], luna_only=True)
    assert [t.request for t in luna_tasks] == ["Click save", "What does the note say?"]

    q = all_tasks[2]
    assert parsing_compare.judge_question(q, "It says to buy SOURDOUGH starter tomorrow.") == (True, [])
    assert parsing_compare.judge_question(q, "It says to buy sourdough.") == (False, ["tomorrow"])
    assert parsing_compare.judge_question(q, "") == (False, ["sourdough", "tomorrow"])


def test_load_tasks_rejects_invalid_and_duplicate_entries(tmp_path):
    bad = _write_json(tmp_path / "bad.json", [
        {"screen": "s1", "request": "Both", "right": [1], "answer": ["yes"]},
    ])
    with pytest.raises(ValueError, match="both"):
        parsing_compare.load_tasks([bad])

    neither = _write_json(tmp_path / "neither.json", [
        {"screen": "s1", "request": "Neither"},
    ])
    with pytest.raises(ValueError, match="right.*answer"):
        parsing_compare.load_tasks([neither])

    dup1 = _write_json(tmp_path / "d1.json", [{"screen": "s1", "request": "Same", "right": [1]}])
    dup2 = _write_json(tmp_path / "d2.json", [{"screen": "s1", "request": "Same", "right": [2]}])
    with pytest.raises(ValueError, match="duplicate"):
        parsing_compare.load_tasks([dup1, dup2])


# --- 3. Redaction step & refusal guards ---


def test_redact_replaces_everywhere_preserving_tree_numbers_and_shape(tmp_path, monkeypatch, capsys):
    runs = _runs_dir(tmp_path, monkeypatch)
    src = runs / "raw"
    dst = runs / "redacted"
    data, ids = _make_window(
        window_title="Jordan's Notes - JORDAN",
        url="https://example.test/jordan/items?owner=JORDAN",
        note_value="Call Jordan about the secret project",
        current="Window: Jordan's Notes\n1 button \"Delete Jordan draft\"\nCall Jordan about the secret project\n",
    )
    _write_json(src / "sample.json", data)
    private = _write_json(tmp_path / "private.json", {
        "replace": {
            "Jordan": "Alex",
            "jordan@example.org": "alex@example.test",
        },
        "texts": {
            "sample": {
                str(ids["note"]): "Buy milk and flour on Tuesday",
            }
        },
    })

    rc = parsing_compare.main(["redact", "--src", str(src), "--out", str(dst), "--private", str(private)])
    assert rc == 0
    stdout = capsys.readouterr().out
    assert "jordan" not in stdout.lower()
    assert "secret project" not in stdout.lower()

    out_data = json.loads((dst / "sample.json").read_text(encoding="utf-8"))
    raw_text = (dst / "sample.json").read_text(encoding="utf-8")
    assert "jordan" not in raw_text.lower()
    assert "secret project" not in raw_text.lower()

    # Same stand-in every time, ignoring case, including URL, window title, and current.
    assert out_data["window"] == "Alex's Notes - Alex"
    assert out_data["url"] == "https://example.test/Alex/items?owner=Alex"
    assert "Alex's Notes" in out_data["current"]
    assert "Delete Alex draft" in out_data["current"]
    assert "Buy milk and flour on Tuesday" in out_data["current"]
    assert isinstance(out_data.get("redacted"), dict) and out_data["redacted"]["version"] == parsing_compare.REDACTED_VERSION

    # Tree numbers and shape stay identical, and editable note value is swapped.
    def shape(node: dict):
        return (node["node"], node["role"], node["subrole"], [shape(k) for k in node["kids"]])

    assert shape(out_data["roots"][0]) == shape(data["roots"][0])

    def find_node(node: dict, target: int) -> dict | None:
        if node["node"] == target:
            return node
        for k in node["kids"]:
            if found := find_node(k, target):
                return found
        return None

    assert find_node(out_data["roots"][0], ids["note"])["value"] == "Buy milk and flour on Tuesday"
    assert find_node(out_data["roots"][0], ids["delete"])["title"] == "Delete Alex draft"


def test_redact_refuses_standin_containing_private_word_and_bad_out(tmp_path, monkeypatch):
    runs = _runs_dir(tmp_path, monkeypatch)
    src = runs / "raw"
    data, _ = _make_window()
    _write_json(src / "sample.json", data)
    bad_private = _write_json(tmp_path / "private.json", {"replace": {"Jordan": "Jordan Two"}})

    with pytest.raises(SystemExit):
        parsing_compare.main(["redact", "--src", str(src), "--out", str(runs / "out"), "--private", str(bad_private)])

    good_private = _write_json(tmp_path / "good.json", {"replace": {"Jordan": "Alex"}})
    with pytest.raises(SystemExit):
        parsing_compare.main(["redact", "--src", str(src), "--out", str(tmp_path / "outside"), "--private", str(good_private)])


def test_run_refuses_unredacted_window_and_leaking_window(tmp_path, monkeypatch, capsys):
    runs = _runs_dir(tmp_path, monkeypatch)
    win_dir = runs / "win"
    data, ids = _make_window()
    _write_json(win_dir / "sample.json", data)
    tasks = _write_json(runs / "tasks.json", [{"screen": "sample", "request": "Click save", "right": [ids["save"]]}])
    private = _write_json(tmp_path / "private.json", {"replace": {"Jordan": "Alex"}})
    out_file = runs / "results.jsonl"

    called = False

    def fail_if_called(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("model should never be called")

    monkeypatch.setattr(parsing_compare, "open_model", fail_if_called)

    # 1. Unredacted window (no redacted marker).
    rc = parsing_compare.main([
        "run", "--windows", str(win_dir), "--tasks", str(tasks),
        "--private", str(private), "--out", str(out_file), "--models", "flash38",
    ])
    assert rc != 0 and not called
    err = capsys.readouterr().err
    assert "redact" in err.lower()
    assert "jordan" not in err.lower()

    # 2. Has redacted marker, but still contains a private word.
    marker = {"version": parsing_compare.REDACTED_VERSION, "private_sha256": parsing_compare.PrivateRules.load(private).sha256}
    leaking = dict(data, redacted=marker)
    _write_json(win_dir / "sample.json", leaking)
    rc = parsing_compare.main([
        "run", "--windows", str(win_dir), "--tasks", str(tasks),
        "--private", str(private), "--out", str(out_file), "--models", "flash38",
    ])
    assert rc != 0 and not called
    err = capsys.readouterr().err
    assert "private" in err.lower()
    assert "jordan" not in err.lower()

    # 3. Output path outside runs/ is refused.
    with pytest.raises(SystemExit):
        parsing_compare.main([
            "run", "--windows", str(win_dir), "--tasks", str(tasks),
            "--private", str(private), "--out", str(tmp_path / "evil.jsonl"), "--models", "flash38",
        ])

    # 4. Private word inside the task request itself is refused.
    clean_data, ids2 = _make_window(
        window_title="Alex's Notes",
        url="https://example.test/alex",
        note_value="Clean note",
        current="Window: Alex's Notes\n",
    )
    clean_data["roots"][0]["kids"][0]["kids"][1]["kids"][1]["title"] = "Delete Alex draft"
    clean_data["redacted"] = marker
    _write_json(win_dir / "sample.json", clean_data)
    bad_tasks = _write_json(runs / "bad_tasks.json", [
        {"screen": "sample", "request": "Open Jordan's draft", "right": [ids2["save"]]},
    ])
    rc = parsing_compare.main([
        "run", "--windows", str(win_dir), "--tasks", str(bad_tasks),
        "--private", str(private), "--out", str(out_file), "--models", "flash38",
    ])
    assert rc != 0 and not called
    err = capsys.readouterr().err
    assert "jordan" not in err.lower()


# --- 4. Concurrent, resumable run with fake models & rate-limit handling ---


def _setup_redacted_fixture(runs: Path, tmp_path: Path):
    raw_dir = runs / "raw"
    win_dir = runs / "redacted"
    data, ids = _make_window(
        window_title="Jordan's Notes",
        url="https://example.test/jordan",
        note_value="Private draft text",
        current="Window: Jordan's Notes\n",
    )
    _write_json(raw_dir / "sample.json", data)
    private = _write_json(tmp_path / "private.json", {
        "replace": {"Jordan": "Alex"},
        "texts": {"sample": {str(ids["note"]): "Remember to water the basil on Friday"}},
    })
    assert parsing_compare.main(["redact", "--src", str(raw_dir), "--out", str(win_dir), "--private", str(private)]) == 0
    t_actions = _write_json(runs / "actions.json", [
        {"screen": "sample", "request": "Save the draft", "right": [ids["save"]], "luna": True},
        {"screen": "sample", "request": "Delete the draft", "right": [ids["delete"]], "luna": False},
    ])
    t_questions = _write_json(runs / "questions.json", [
        {"screen": "sample", "request": "When should I water the basil?", "answer": ["friday"], "luna": True},
    ])
    return win_dir, private, [t_actions, t_questions], ids


def test_run_concurrent_resumable_and_summary(tmp_path, monkeypatch, config, keychain, capsys):
    runs = _runs_dir(tmp_path, monkeypatch)
    win_dir, private, task_files, ids = _setup_redacted_fixture(runs, tmp_path)
    out_file = runs / "out.jsonl"
    capsys.readouterr()

    # Fake Gemini HTTP server answering right for Save & question, wrong (Save) for Delete on Plain list.
    screen = parsing_compare.Screen.load(win_dir / "sample.json")
    save_by_list = {f: screen.tree_to_ids(f)[ids["save"]][0] for f in ("grouped", "plain")}
    del_by_list = {f: screen.tree_to_ids(f)[ids["delete"]][0] for f in ("grouped", "plain")}

    active = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def reply(body, _idx):
        with lock:
            active["now"] += 1
            active["peak"] = max(active["peak"], active["now"])
        try:
            time.sleep(0.05)
            req_text = body["messages"][1]["content"]
            obs_text = body["messages"][-1]["content"]
            form = "plain" if listing.NESTING in obs_text else "grouped"
            if "water the basil" in req_text:
                return _chat_reply({"tool_name": "answer", "content": "Water the basil on Friday."}, prompt_tokens=200, out_tokens=15, complete=True)
            if "Delete the draft" in req_text:
                picked = save_by_list[form] if form == "plain" else del_by_list[form]
                return _chat_reply({"tool_name": "click", "element": "target", "id": picked}, prompt_tokens=300, out_tokens=20, complete=True)
            return _chat_reply({"tool_name": "click", "element": "Save draft", "id": save_by_list[form]}, prompt_tokens=250, out_tokens=18, complete=True)
        finally:
            with lock:
                active["now"] -= 1

    fake = _fake_http(reply)
    try:
        key.store(fake.host, "fake-key")
        monkeypatch.setitem(
            listbench.MODELS, "flash38",
            Cloud(f"{fake.url}/v1", "gemini-3.8-flash", "medium", tier=""),
        )
        rc = parsing_compare.main([
            "run", "--windows", str(win_dir), "--tasks", *map(str, task_files),
            "--private", str(private), "--out", str(out_file),
            "--models", "flash38", "--concurrency", "3",
        ])
        assert rc == 0
        assert active["peak"] >= 2
        assert len(fake.requests) == 6  # 3 tasks * 2 lists
        rows = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 6

        # Resuming skips every already-finished job and makes zero new requests.
        before = len(fake.requests)
        rc2 = parsing_compare.main([
            "run", "--windows", str(win_dir), "--tasks", *map(str, task_files),
            "--private", str(private), "--out", str(out_file),
            "--models", "flash38", "--concurrency", "3",
        ])
        assert rc2 == 0
        assert len(fake.requests) == before

        # Summary prints the table and the Plain list miss with expected and chosen numbers and lines.
        capsys.readouterr()
        rc3 = parsing_compare.main(["summary", str(out_file)])
        assert rc3 == 0
        report = capsys.readouterr().out
        assert "flash38" in report
        assert "grouped" in report and "plain" in report
        assert "3/3" in report  # grouped: all 3 right
        assert "2/3" in report  # plain: Save and question right, Delete missed
        assert f"[{ids['delete']}]" in report
        assert f"[{ids['save']}]" in report
        assert "Delete Alex draft" in report
        assert "Save draft" in report
        assert "Jordan" not in report
    finally:
        fake.close()


def test_run_handles_rate_limit_without_counting_as_wrong(tmp_path, monkeypatch, config, keychain, capsys):
    runs = _runs_dir(tmp_path, monkeypatch)
    win_dir, private, task_files, ids = _setup_redacted_fixture(runs, tmp_path)
    out_file = runs / "out.jsonl"
    capsys.readouterr()

    screen = parsing_compare.Screen.load(win_dir / "sample.json")
    save_by_list = {f: screen.tree_to_ids(f)[ids["save"]][0] for f in ("grouped", "plain")}

    def reply(body, idx):
        if idx == 0:
            req_text = body["messages"][1]["content"]
            obs_text = body["messages"][-1]["content"]
            form = "plain" if listing.NESTING in obs_text else "grouped"
            if "water the basil" in req_text:
                return _chat_reply({"tool_name": "answer", "content": "Friday."}, complete=True)
            return _chat_reply({"tool_name": "click", "element": "Save draft", "id": save_by_list[form]}, complete=True)
        return 429, '{"quotaId": "RequestsPerDayPerProject", "retryDelay": "5s"}', {"Content-Type": "application/json"}

    fake = _fake_http(reply)
    try:
        key.store(fake.host, "fake-key")
        monkeypatch.setitem(
            listbench.MODELS, "flash38",
            Cloud(f"{fake.url}/v1", "gemini-3.8-flash", "medium", tier=""),
        )
        rc = parsing_compare.main([
            "run", "--windows", str(win_dir), "--tasks", *map(str, task_files),
            "--private", str(private), "--out", str(out_file),
            "--models", "flash38", "--concurrency", "1",
        ])
        assert rc == 0
        rows = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines()]
        # Only the first successful call is written as a finished judged row; rate-limited call is NOT counted wrong.
        assert len(rows) == 1 and rows[0]["counts"] is True and rows[0]["ok"] is True
        lost = out_file.with_suffix(".lost.jsonl")
        assert lost.exists()
        lost_rows = [json.loads(line) for line in lost.read_text(encoding="utf-8").splitlines()]
        assert lost_rows and all(r["counts"] is False for r in lost_rows)
        assert any(r["reason"] == "rate_limit" for r in lost_rows)
        # Summary counts only finished rows (1/1) and notes the uncounted rate-limited call.
        capsys.readouterr()
        assert parsing_compare.main(["summary", str(out_file)]) == 0
        summary_out = capsys.readouterr().out
        assert "1/1" in summary_out
        assert "rate" in summary_out.lower() or "not counted" in summary_out.lower()
    finally:
        fake.close()


def test_redact_swaps_blanked_editable_value_and_rejects_unknown_node(tmp_path, monkeypatch):
    runs = _runs_dir(tmp_path, monkeypatch)
    src = runs / "raw"
    dst = runs / "redacted"
    data, ids = _make_window(note_value=None)
    _write_json(src / "sample.json", data)
    private = _write_json(tmp_path / "private.json", {
        "replace": {"Jordan": "Alex"},
        "texts": {"sample": {str(ids["note"]): "Editable note invented text"}},
    })
    assert parsing_compare.main(["redact", "--src", str(src), "--out", str(dst), "--private", str(private)]) == 0
    screen = parsing_compare.Screen.load(dst / "sample.json")
    assert "Editable note invented text" in screen.listing("plain").text
    assert "Editable note invented text" in screen.listing("grouped").text

    bad_node = _write_json(tmp_path / "bad_node.json", {"texts": {"sample": {"9999": "oops"}}})
    with pytest.raises(SystemExit):
        parsing_compare.main(["redact", "--src", str(src), "--out", str(runs / "out2"), "--private", str(bad_node)])


def test_run_pauses_on_transient_rate_limit_and_supports_luna(tmp_path, monkeypatch, config, keychain, capsys):
    from jumpseat.model import oauth
    from jumpseat.model.client import Model

    runs = _runs_dir(tmp_path, monkeypatch)
    win_dir, private, task_files, ids = _setup_redacted_fixture(runs, tmp_path)
    out_file = runs / "out.jsonl"
    capsys.readouterr()

    waited = []
    monkeypatch.setattr(Model, "_wait", lambda self, seconds, stop: waited.append(seconds))

    # Fake Gemini returns transient 429 once, then succeeds.
    screen = parsing_compare.Screen.load(win_dir / "sample.json")
    save_by_list = {f: screen.tree_to_ids(f)[ids["save"]][0] for f in ("grouped", "plain")}
    del_by_list = {f: screen.tree_to_ids(f)[ids["delete"]][0] for f in ("grouped", "plain")}
    seen_429 = {"done": False}

    def gemini_reply(body, idx):
        if not seen_429["done"]:
            seen_429["done"] = True
            return 429, '{"error": {"message": "rate limit"}}', {"Retry-After": "1", "Content-Type": "application/json"}
        req_text = body["messages"][1]["content"]
        obs_text = body["messages"][-1]["content"]
        form = "plain" if listing.NESTING in obs_text else "grouped"
        if "water the basil" in req_text:
            return _chat_reply({"tool_name": "answer", "content": "Friday."}, prompt_tokens=150, out_tokens=12, complete=True)
        picked = del_by_list[form] if "Delete the draft" in req_text else save_by_list[form]
        return _chat_reply({"tool_name": "click", "element": "target", "id": picked}, prompt_tokens=180, out_tokens=15, complete=True)

    # Fake OpenAI Responses SSE endpoint for Luna (only luna: true tasks -> Save & question).
    def luna_reply(body, _idx):
        req_text = "\n".join(str(m.get("content", "")) for m in body["input"][:-1])
        obs_text = body["input"][-1]["content"]
        form = "plain" if listing.NESTING in obs_text else "grouped"
        if "water the basil" in req_text:
            payload = {"thought": "", "tool_call": {"tool_name": "answer", "content": "Water on Monday."}, "request_complete": True}
        else:
            payload = {"thought": "", "tool_call": {"tool_name": "click", "element": "Save draft", "id": save_by_list[form]}, "request_complete": True}
        event = {
            "type": "response.completed",
            "response": {
                "id": "r1",
                "model": "gpt-6-luna",
                "status": "completed",
                "output": [{"type": "function_call", "name": "action", "arguments": json.dumps(payload)}],
                "usage": {"input_tokens": 220, "output_tokens": 25, "total_tokens": 245},
            },
        }
        return 200, f"data: {json.dumps(event)}\n\n", {"Content-Type": "text/event-stream"}

    fake_gemini = _fake_http(gemini_reply)
    fake_luna = _fake_http(luna_reply)
    try:
        key.store(fake_gemini.host, "fake-key")
        monkeypatch.setitem(
            listbench.MODELS, "flash38",
            Cloud(f"{fake_gemini.url}/v1", "gemini-3.8-flash", "medium", tier=""),
        )
        session = oauth.ChatGPTSession(
            access_token="jwt-test-secret",
            refresh_token="jwt-test-refresh",
            client_id="oaiapp_test",
            ext_agent_host_id="host-test",
            expires_at=time.time() + 3600,
            scope=oauth.OPENAI_SCOPES,
        )
        key.store_blob(oauth.CHATGPT_ACCOUNT, session.to_record())

        real_chatgpt = parsing_compare._TrackedModel.chatgpt

        def redirected(cls, cloud_cfg, auth):
            m = real_chatgpt(cloud_cfg, auth)
            m._url = fake_luna.url
            return m

        monkeypatch.setattr(parsing_compare._TrackedModel, "chatgpt", classmethod(redirected))

        rc1 = parsing_compare.main([
            "run", "--windows", str(win_dir), "--tasks", *map(str, task_files),
            "--private", str(private), "--out", str(out_file),
            "--models", "flash38", "--concurrency", "1",
        ])
        assert rc1 == 0 and waited

        rc2 = parsing_compare.main([
            "run", "--windows", str(win_dir), "--tasks", *map(str, task_files),
            "--private", str(private), "--out", str(out_file),
            "--models", "luna", "--luna", "--concurrency", "2",
        ])
        assert rc2 == 0

        capsys.readouterr()
        assert parsing_compare.main(["summary", str(out_file)]) == 0
        summary_out = capsys.readouterr().out
        assert "flash38" in summary_out and "luna" in summary_out
        assert "missing: ['friday']" in summary_out
        assert "Water on Monday." in summary_out
    finally:
        fake_gemini.close()
        fake_luna.close()


def test_whole_field_swap_covers_descendants_and_stale_rules_require_redaction(tmp_path):
    data, ids = _make_window(note_value=None)
    field = data["roots"][0]["kids"][0]["kids"][1]["kids"][2]
    field["kids"] = [ax_snapshot.encode(Node("AXStaticText", _rect(), _rect(), value="private fragment"),
                                       itertools.count(ids["note"] + 1))]
    path = _write_json(tmp_path / "rules.json", {"texts": {"sample": {str(ids["note"]): "stand-in"}}})
    rules = parsing_compare.PrivateRules.load(path)
    redacted, _, _ = parsing_compare.redact_window(data, "sample", rules)
    screen = parsing_compare.Screen(redacted, "sample")
    assert "private fragment" not in screen.observation_text("plain")
    assert parsing_compare._verify_before_run({"sample": screen}, [], rules) is None
    changed = parsing_compare.PrivateRules.load(_write_json(path, {}))
    assert "redact it again" in parsing_compare._verify_before_run({"sample": screen}, [], changed).lower()
