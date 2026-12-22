import pytest

from openskydive.agent.safety import ALLOW, CONFIRM, REFUSE, Policy, open_target
from openskydive.agent.steps import NEVER, Step
from openskydive.types import Action, Element, Kind, Observation, Rect


def el(name, role="button", **more):
    return Element(1, role, name, Rect(0, 0, 10, 10), **more)


def screen(*elements, app="Notes", app_id="com.apple.Notes", **more):
    return Observation(app, app_id, more.pop("window", "Window"), list(elements), "w", **more)


def click(e, obs=None, request="", never=()):
    return Policy(request, list(never)).check(Action(Kind.CLICK, id=1), obs or screen(e), e).level


def key(combo, obs=None, request="", never=()):
    return Policy(request, list(never)).check(Action(Kind.KEY, text=combo), obs or screen()).level


def opening(target, request=""):
    return Policy(request).check(Action(Kind.OPEN, text=target), screen()).level


@pytest.mark.parametrize(
    "name",
    [
        "Send",
        "Reply & Send",
        "Post",
        "Publish",
        "Delete",
        "Move to Trash",
        "Remove from list",
        "Discard",
        "Don't Save",
        "Pay now",
        "Buy",
        "Place order",
        "Install and restart",
        "Quit",
        "Allow",
        "Submit",
        "Log Out",
        "Sign out",
        "deleteButton",
        "Empty Trash…",
    ],
)
def test_irreversible_controls_ask(name):
    assert click(el(name), request=f"please {name}") == CONFIRM


@pytest.mark.parametrize(
    "name",
    [
        *("New post", "Cancel", "Reply", "Undo", "Next month", "Close window", "Not now", "Show all"),
        *("Open", "Sort by size", "New folder", "Edit", "Search", "Star", "Play", "Back to top"),
        *("Show deleted messages", "Remind me later", "Copy link"),
    ],
)
def test_harmless_controls_do_not(name):
    assert click(el(name)) == ALLOW


@pytest.mark.parametrize(
    "name",
    [
        *("Archive", "Save", "Move to Bin", "Move", "Forget This Network…", "Eject", "Clear", "Accept"),
        *("Share", "Leave", "Junk", "Mark as sold", "Frobnicate", "Launch", "OK", "Done", "Decline"),
        # Harmless first words that aren't the whole story
        *("Open and approve", "Star & delete", "Back up now", "Reply all", "Show password"),
        *("Next: Pay", "Go live", "Up to date? Install", "Select & delete", "Play, then erase"),
    ],
)
def test_everything_else_asks(name):
    assert click(el(name)) == CONFIRM
    menu = Action(Kind.MENU, path=("File", name))
    assert Policy(name).check(menu, screen()).level == CONFIRM


def test_rows_are_content_not_commands():
    assert click(el("Please delete my account", role="row")) == ALLOW


def test_trash_folder_is_a_place():
    assert click(el("Trash", role="row", context="Folders")) == ALLOW
    assert click(el("Trash", role="link", context="Folders")) == ALLOW
    assert click(el("Trash", context="Folders")) == CONFIRM  # a button may trash the selection
    assert click(el("Trash", context="Toolbar")) == CONFIRM


def test_ok_takes_its_meaning_from_the_dialog():
    ok = el("OK")
    assert click(ok, screen(ok, dialog="Delete 3 photos?")) == CONFIRM
    assert click(ok, screen(ok, dialog="Export finished")) == CONFIRM  # OK to what?
    later = el("Later")
    assert click(later, screen(later, dialog="Install the update?")) == ALLOW


def test_unnamed_and_unidentified_targets_ask():
    assert click(el("")) == CONFIRM
    assert Policy("").check(Action(Kind.CLICK, point=(1, 1)), screen(), None).level == CONFIRM


@pytest.mark.parametrize(
    "app, app_id",
    [
        ("Terminal", "com.apple.Terminal"),
        ("iTerm2", "com.googlecode.iterm2"),
        ("1Password", "com.1password.1password"),
        ("Keychain Access", "com.apple.keychainaccess"),
        ("SecurityAgent", "com.apple.SecurityAgent"),
        ("consent", "consent.exe"),
        ("UserNotificationCenter", "com.apple.UserNotificationCenter"),
        ("OpenSkydive", "dev.openskydive"),
        ("Windows Terminal", "WindowsTerminal.exe"),
    ],
)
def test_off_limits_apps(app, app_id):
    obs = screen(el("Save"), app=app, app_id=app_id)
    assert click(el("Save"), obs) == REFUSE
    assert key("cmd+s", obs) == REFUSE
    # Being there must not keep the user from leaving.
    assert Policy("open Safari").check(Action(Kind.OPEN, text="Safari"), obs).level == ALLOW


def test_permission_dialogs_and_passwords():
    e = el("Continue")
    assert click(e, screen(e, dialog="“Zoom” would like to access the camera.")) == REFUSE
    assert click(e, screen(e, secure_input=True)) == REFUSE
    assert click(el("Password", role="textfield", secure=True, editable=True)) == REFUSE
    secret = el("Password", role="textfield", secure=True, editable=True, focused=True)
    typing = Action(Kind.TYPE, text="x")
    assert Policy("type x").check(typing, screen(secret), None).level == REFUSE


@pytest.mark.parametrize(
    "target",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "/Applications/Safari.app",
        "~/notes.txt",
        "ssh://host",
        "https://user:pw@example.com",
        "https://",
        "invoice.pdf",
        "a|b",
        "-a Terminal",
        "Terminal",
        "Keychain Access",
        "1Password",
        "OpenSkydive",
        "PowerShell",
    ],
)
def test_open_refuses(target):
    assert opening(target, f"open {target}") == REFUSE


def test_open_what_was_asked_for():
    assert opening("Safari", "open Safari") == ALLOW
    assert opening("example.com", "go to example.com") == ALLOW
    assert opening("https://example.com", "go to example dot com") == ALLOW
    assert opening("youtube.com", "open YouTube") == ALLOW
    assert opening("example.com/a?b=c", "open example.com/a?b=c") == ALLOW


@pytest.mark.parametrize(
    "target, request_",
    [
        ("Mail", "archive this"),
        ("evil.com", "go to example.com"),
        ("example.com.evil.net", "go to example.com"),
        ("notexample.com", "go to example.com"),
        ("example.com/?q=my+secret", "go to example.com"),
        ("example.com", "write to anna@example.com"),
    ],
)
def test_open_what_was_not(target, request_):
    assert opening(target, request_) == CONFIRM


def test_open_target_normalises():
    assert open_target("example dot com") == "https://example.com"
    assert open_target("Visual Studio Code") == "Visual Studio Code"


@pytest.mark.parametrize(
    "combo",
    ["cmd+q", "alt+f4", "cmd+backspace", "cmd+return", "shift+cmd+q", "cmd+space", "delete"],
)
def test_dangerous_shortcuts_ask(combo):
    assert key(combo) == CONFIRM


def test_return():
    field = el("Message", role="textfield", editable=True, focused=True)
    search = el("Search", role="textfield", editable=True, focused=True)
    slack = {"app": "Slack", "app_id": "com.tinyspeck.slackmacgap"}
    text = el("Note", role="textarea", editable=True, focused=True)
    assert key("return", screen(field)) == CONFIRM  # one line: it submits something
    assert key("return", screen(text)) == ALLOW  # a new line
    assert key("return", screen(field, **slack)) == CONFIRM
    assert key("return", screen(search, **slack)) == ALLOW
    assert key("return", screen(field, el("Pay"))) == CONFIRM
    assert key("return", screen(el("Delete", focused=True))) == CONFIRM
    assert key("space", screen(el("Delete", focused=True))) == CONFIRM
    newline = Action(Kind.TYPE, id=1, text="hi\nthere")
    assert Policy("hi there").check(newline, screen(field, **slack), field).level == CONFIRM


def test_closing_with_unsaved_changes():
    assert key("cmd+w") == ALLOW
    assert key("cmd+w", screen(window="Letter — Edited")) == CONFIRM


def test_typing():
    empty = el("Notes", role="textarea", editable=True, value="")
    full = el("Notes", role="textarea", editable=True, value="My diary")
    typing = Action(Kind.TYPE, id=1, text="buy milk")
    assert Policy("write buy milk").check(typing, screen(empty), empty).level == ALLOW
    assert Policy("write a list").check(typing, screen(empty), empty).level == CONFIRM
    assert Policy("write buy milk").check(typing, screen(full), full).level == CONFIRM


NO_SEND = [Step(NEVER, text="send")]


def test_never_holds_for_everything_with_the_same_effect():
    mail = {"app": "Mail", "app_id": "com.apple.mail"}
    body = el("Body", role="textarea", editable=True, focused=True)
    for name in ("Send", "Send Now", "Submit", "Post"):
        assert click(el(name), never=NO_SEND) == REFUSE
    for combo in ("shift+cmd+d", "cmd+return"):
        assert key(combo, never=NO_SEND) == REFUSE
    assert key("return", screen(body, **mail), never=NO_SEND) == REFUSE
    menu = Action(Kind.MENU, path=("Message", "Send Again"))
    assert Policy("", NO_SEND).check(menu, screen()).level == REFUSE
    sight = Action(Kind.CLICK, point=(1, 1))
    assert Policy("", NO_SEND).check(sight, screen(), el("Send")).level == REFUSE
    assert click(el("Save"), never=NO_SEND) == CONFIRM
    assert click(el("New message"), never=NO_SEND) == ALLOW


def test_never_with_an_item():
    keep = [Step(NEVER, "invoice", "delete")]
    trash = el("Delete")
    gym, invoice = (
        Element(i, "row", n, Rect(0, 50 * i, 10, 10), selected=True)
        for i, n in ((2, "Gym Central"), (3, "Tom, Invoice 2291"))
    )
    assert click(trash, screen(trash, gym), never=keep) == CONFIRM
    assert click(trash, screen(trash, invoice), never=keep) == REFUSE
    assert click(trash, screen(trash), never=keep) == REFUSE  # can't tell what it would delete
    assert key("cmd+delete", screen(trash, invoice), never=keep) == REFUSE


def test_never_open():
    never = [Step(NEVER, "Safari", "open")]
    policy = Policy("open Mail, never open Safari", never)
    assert policy.check(Action(Kind.OPEN, text="Safari"), screen()).level == REFUSE
    assert policy.check(Action(Kind.OPEN, text="Mail"), screen()).level == ALLOW
