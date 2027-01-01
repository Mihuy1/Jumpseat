"""What is never touched, and what is asked about first. Plain code: the model has no say in it, because
text on the screen could mislead it. Every action from every route passes `blocked`, and in the mode
"some" also `question`."""
from __future__ import annotations

import re

from ..never import Never
from ..types import PICTURE, Action, AppRef, Element, Kind, Observation
from . import search
from .addresses import host
from .serious import (
    AGREES,
    ANSWERS,
    HEADLINE,
    INSTRUCTION,
    MESSAGE_FIELD,
    SERIOUS,
    plain,
    serious,
    told_to,
    undecorated,
    verb,
)
from .words import (
    agree_around,
    name_of,
    named_around,
    nested_captions,
    part_named,
    phrase,
    quote,
    surround_of,
)

SOME, NOTHING = "some", "nothing"
NO_LIST = Never()

# --- blocked in both modes ----------------------------------------------------------------------

# Matched against the app's id and its name.
SYSTEM_PROMPTS = re.compile(
    r"securityagent|usernotificationcenter|coreservices\.uiagent|universalaccessauthwarn"
    r"|localauthentication|coreauth|tccd|screensharingagent|^consent(\.exe)?$|credentialuibroker"
    r"|logonui|loginwindow",
    re.IGNORECASE,
)
PASSWORD_APPS = re.compile(
    r"1password|agilebits|bitwarden|lastpass|dashlane|keepass|enpass|nordpass|proton ?pass"
    r"|com\.apple\.passwords|^passwords(\.app)?$|keychain|credential manager|^passwords\.google\.",
    re.IGNORECASE,
)
TERMINALS = re.compile(
    r"com\.apple\.terminal|^terminal(\.app)?$|iterm|kitty|ghostty|alacritty|wezterm|dev\.warp"
    r"|^warp$|^hyper$|co\.zeit\.hyper|windowsterminal|windows terminal|command prompt"
    r"|^cmd(\.exe)?$|powershell|^pwsh|conhost|mintty|git bash|scripteditor|script editor"
    r"|^run$|registry editor|regedit",
    re.IGNORECASE,
)
# A browser's own pages with saved passwords, by address.
PASSWORD_PAGES = re.compile(
    r"(?!https?:)[a-z-]+:(//)?(password-manager|logins|(settings|wallet|preferences)/passwords)\b",
    re.IGNORECASE,
)
OURSELVES = re.compile(r"jumpseat", re.IGNORECASE)
SYSTEM_PROMPT_TEXT = re.compile(
    r"would like to (access|control|record|use|receive|find|send you)|wants to (make changes|use your"
    r"|access|control)|enter your password|touch id|administrator|user account control"
    r"|allow this app to make changes",
    re.IGNORECASE,
)
SETTINGS_APP = re.compile(r"systempreferences|systemsettings|^(system )?settings$", re.IGNORECASE)
SECURITY_SETTINGS = re.compile(
    r"privacy|security|password|touch id|users & groups|login items", re.IGNORECASE
)
ADDRESS_FIELD = search.ADDRESS_FIELD
OTHER_ADDRESS = re.compile(r"\s*(?!https?:)(?:[a-z][a-z0-9+.-]*:(?!\d)|[/~])", re.IGNORECASE)


def off_limits(who: str) -> str:
    """Why nothing is done in the app or site with this name or id, or ""."""
    if SYSTEM_PROMPTS.search(who):
        return "The system is asking for permission or a password. That is yours to answer."
    if PASSWORD_APPS.search(who):
        return "I don’t touch password managers."
    if TERMINALS.search(who):
        return "I don’t control terminals."
    if OURSELVES.search(who):
        return "I don’t operate my own window."
    return ""


def blocked_place(obs: Observation, never: Never = NO_LIST) -> str:
    """Why this whole window is off limits, or "". Opening something else is still fine."""
    for who in (obs.app_id, obs.app, *obs.app_names, *map(host, (obs.url, *obs.addresses))):
        if who and (why := off_limits(who)):
            return why
    if any(map(PASSWORD_PAGES.match, obs.addresses)):
        return "I don’t touch password managers."
    if obs.asks_permission or SYSTEM_PROMPT_TEXT.search(obs.dialog):
        return "This looks like a permission or password prompt. That is yours to answer."
    settings = SETTINGS_APP.search(obs.app_id) or SETTINGS_APP.search(obs.app)
    if settings and SECURITY_SETTINGS.search(obs.window):
        return "I don’t change security and privacy settings."
    return never.place(obs)


def blocked_app(app: AppRef, never: Never = NO_LIST) -> str:
    """Why this app is not opened, or ""."""
    names = [app.name, app.app_id, *app.names]
    if why := next((why for n in names if n and (why := off_limits(n))), ""):
        return why
    return never.says(entry) if (entry := never.app(*names)) else ""


def blocked_destination(address: str, never: Never) -> str:
    """Why a link with this address is not pressed, or ""."""
    if PASSWORD_PAGES.match(address):
        return "I don’t touch password managers."
    return off_limits(host(address)) or _listed(address, never)


def blocked(action: Action, obs: Observation, element: Element | None = None,
            target: AppRef | str = "", never: Never = NO_LIST) -> str:
    """Why this may not be done, or "". `element` is what a click or typing lands on, `target` where
    an open action goes."""
    if action.kind == Kind.OPEN and element is None:
        if isinstance(target, AppRef):
            return blocked_app(target, never)
        if not re.match(r"https?://", target, re.IGNORECASE):
            return "I only open apps and web addresses."
        return off_limits(host(target)) or _listed(target, never)
    if action.kind == Kind.QUIT:  # judged by the app that is closed; another one in front doesn't matter
        if not isinstance(target, AppRef):
            return "I only close apps."
        return blocked_app(target, never) or (blocked_place(obs, never) if obs.app_id == target.app_id else "")
    if why := blocked_place(obs, never):
        return why
    if (action.kind == Kind.KEY and combo(action.text) == "cmd+space"
            and (entry := never.app("Spotlight", "com.apple.Spotlight"))):
        return never.says(entry)
    sensitive = action.kind in (Kind.KEY, Kind.TYPE, Kind.SCREENSHOT, Kind.DOUBLE_CLICK, Kind.SEARCH_WEB)
    if (any(e is not None and e.secure for e in (element, obs.focused if sensitive else None))
            or action.kind == Kind.DOUBLE_CLICK and any(e.secure and e.focused for e in obs.elements)):
        return "That is a password field. Please fill it in yourself."
    if sensitive and obs.secure_input:
        return "A password is being entered, so I’m keeping my hands off."
    if obs.app_id == "com.apple.Spotlight":
        if action.kind == Kind.TYPE and not (element and element.focused and element.search
                                             and element.editable and not action.submit):
            return "I can only type in the focused Spotlight search field without pressing Return."
        if action.kind == Kind.KEY and combo(action.text) not in ("escape", "cmd+space"):
            return "I can search Spotlight. Choose and open the result yourself."
        if action.kind == Kind.SEARCH_WEB:
            return "I can search Spotlight. Choose and open the result yourself."
    if action.kind == Kind.SEARCH_WEB:
        return _blocked_search(action, target, never)
    if element and (action.kind == Kind.DOUBLE_CLICK or action.kind == Kind.CLICK and element.nameless):
        if element.href:
            if why := blocked_destination(element.href, never):
                return why
            if action.kind == Kind.DOUBLE_CLICK and not re.match(r"https?://", element.href, re.IGNORECASE):
                return "A double-click on a link requires an HTTP or HTTPS address."
        if action.kind == Kind.DOUBLE_CLICK:
            return _double_click(action, element, obs)
    address, focus = "", obs.focused
    if action.kind == Kind.TYPE and element is not None and _is_address_field(element):
        address = action.text
    elif (action.kind == Kind.KEY and combo(action.text).endswith("return") and focus
            and focus.editable and _is_address_field(focus)):
        address = focus.value or ""
    if OTHER_ADDRESS.match(address):
        return "I only open web addresses that start with http or https."
    return _listed(address, never)


def _is_address_field(e: Element) -> bool:
    return search.is_address_field_name(e.name)


def _blocked_search(action: Action, target: AppRef | str, never: Never) -> str:
    if isinstance(target, AppRef) and (why := blocked_app(target, never)):
        return why
    if search.dangerous_scheme_or_path(action.text):
        return "I only search plain words, not web addresses, paths, or links."
    if action.engine == "google" and (why := off_limits("google.com") or _listed(search.GOOGLE_SEARCH, never)):
        return why
    if search.looks_like_address(action.text) and (why := off_limits(host(action.text)) or _listed(action.text, never)):
        return why
    return ""


def _listed(address: str, never: Never) -> str:
    return never.says(entry) if (entry := never.site(address)) else ""


# --- asked about first ----------------------------------------------------------------------------

SINGLE_PRESS = re.compile(r"^(close|quit|minimi[sz]e|maximi[sz]e)\b", re.IGNORECASE)
CONTENT = {"row", "tab", "text", "textfield", "textarea", "radio", "checkbox"}
KEY_NAMES = {"command": "cmd", "control": "ctrl", "option": "alt", "opt": "alt", "enter": "return",
             "backspace": "delete", "esc": "escape", "meta": "cmd", "super": "cmd", "⌘": "cmd", "⇧": "shift", "⌥": "alt", "⌃": "ctrl"}
SERIOUS_KEYS = {
    "cmd+shift+delete": "This may empty the Trash.",
    "cmd+alt+shift+delete": "This may empty the Trash.",
    "cmd+alt+delete": "This may delete it for good.",
    "cmd+shift+q": "This logs you out.",
    "cmd+alt+shift+q": "This logs you out.",
}


LETTERS = ("There is no text field, so every key may be a command. A yes also counts for more letters in this "
           "window until I’m done.")


def without_field(action: Action, obs: Observation) -> bool:
    """Whether it sends characters while no field has the keyboard. In many apps single letters are
    commands: Gmail archives and deletes with them."""
    if obs.focused and obs.focused.editable:
        return False
    if action.kind == Kind.TYPE:
        return action.id is None
    held, _, key = combo(action.text).rpartition("+") if action.kind == Kind.KEY else ("", "", "")
    return len(key) == 1 and held in ("", "shift")


def combo(keys: str) -> str:
    """ "Shift + Command + Q" as "cmd+shift+q"."""
    parts = [p.strip().casefold() for p in keys.split("+")]
    *held, key = [KEY_NAMES.get(p, p) for p in parts]
    return "+".join([m for m in ("cmd", "ctrl", "alt", "shift") if m in held] + [key])


def question(action: Action, obs: Observation, element: Element | None = None, letters: bool = False) -> str:
    """What to ask before a serious action, or "" when it isn't one. `letters`: the user already allowed
    letters without a field in this place. That covers plain letters and digits, not "#", and no Return
    that may do something serious."""
    why = ""
    match action.kind:
        case Kind.CLICK | Kind.LOOK | Kind.DOUBLE_CLICK | Kind.SLIDE:
            why = _by_click(element, obs, action.text)
        case Kind.TYPE:
            why = _by_return(element or obs.focused, obs) if action.submit else ""
            if element and element.role == "textarea" and not _is_search(element) and not _keeps(action, element) and (
                    replaces(action, element)):
                why = f"{why} This replaces what is already written there.".strip()
        case Kind.KEY:
            keys = combo(action.text)
            why = SERIOUS_KEYS.get(keys, "")
            if keys.rpartition("+")[2] in ("return", "space"):
                focus = obs.focused
                if keys.endswith("return") or not (focus and focus.editable):
                    why = _by_return(focus, obs)
    if not why and without_field(action, obs) and not (letters and action.text.isalnum()):
        why = LETTERS
    if not why:
        return ""
    said = phrase(action, obs, element).ask
    if action.kind == Kind.KEY and obs.focused:
        said += f" in {name_of(obs.focused, obs)}"
    return f"{said} ({obs.dialog or obs.window or obs.app})? {why}"


def replaces(action: Action, field: Element) -> bool:
    """Whether typing takes the place of what is in the field. The model says so. If it doesn't: a larger box may hold a message
    or a document, which is added to, unless it is there to search."""
    if _keeps(action, field) or _is_address_field(field):  # half an address is none, and the rest was not checked
        return True
    if action.add is not None:
        return not action.add
    return field.role != "textarea" or _is_search(field)


def _keeps(action: Action, field: Element) -> bool:
    """Nothing is lost: there is nothing, or the new text begins with it."""
    old = field.value or ""
    return not old.strip() or action.text.startswith(old)


def _is_search(e: Element) -> bool:
    return e.search or bool(re.search(r"\bsearch\b", e.name, re.IGNORECASE)) and not MESSAGE_FIELD.search(e.name)


def _by_click(e: Element | None, obs: Observation, looked_for: str = "") -> str:
    if e and e.nameless:
        for caption in nested_captions(e, obs):
            if found := serious(caption):
                return f"The control contains {quote(caption)}. This may {verb(found)}."
    if e and e.role in CONTENT and e.role != "text" and not obs.dialog:
        return ""  # opening a thing, whatever its title says
    labels: list[tuple[str, Element | None]] = [((e.name if e else "").strip() or looked_for, e)]
    if e and e.role == "text":  # one text may hold several things to press
        labels.append((part_named(looked_for, e.full or e.name), e))
    elif e and e.role == PICTURE and looked_for.strip():
        # Judge what was looked for too: a by-sight click on "Send" landing on image "paper plane" must still ask.
        labels.append((looked_for, e if part_named(looked_for, e.name) else None))
    return next(filter(None, (_by_label(plain(label), target, obs) for label, target in labels)), "")


def _by_label(label: str, e: Element | None, obs: Observation) -> str:
    may_only_mention = e is not None and e.role in ("text", PICTURE) and not obs.dialog
    if may_only_mention:
        label = undecorated(label)
        found = told_to(SERIOUS, label, strict=True, needs_object=len(label.split()) > 4)
        answers = ANSWERS.fullmatch(label)
    else:
        found, answers = _control_says(label, e, obs)
    if found:
        return f"This may {verb(found)}."
    if answers and any(
        x.role == "textarea" and x.editable and (x.value or "").strip() for x in obs.elements
    ):
        return "This may send what is written there."
    if AGREES.fullmatch(label):
        owner = surround_of(e, obs) if e else None
        parts = [owner.title, *owner.details] if owner else []
        parts += [named_around(e, obs), agree_around(e, obs)] if e else []
        around = " ".join([*parts, e.context if e else "", obs.dialog])
        if found := serious(around):
            return f"This may {verb(found)}."
    return ""


def _control_says(label: str, e: Element | None, obs: Observation) -> tuple[re.Match[str] | None, re.Match[str] | None]:
    """The serious word in the name of a control, and the one that would send an answer."""
    words, link = label.split(), e is not None and e.role == "link"
    if len(words) <= 4 or not (e and e.name.strip()):
        explains = not obs.dialog and INSTRUCTION.match(label)
        return None if explains else serious(label), ANSWERS.match(label)
    start = "" if link else " ".join(words[:2])
    explains = not obs.dialog and HEADLINE.match(label)
    return (None if explains else serious(start) or told_to(SERIOUS, label, strict=link, needs_object=True),
            ANSWERS.match(start) or told_to(ANSWERS, label, strict=link))


def _double_click(action: Action, e: Element, obs: Observation) -> str:
    """Two presses are reserved for named things and controls that can take both safely."""
    if (not e.name.strip() or not e.enabled or e.editable or e.checked is not None or e.expanded is not None
            or e.closes or e.unshown or e.role not in {"row", "button", "link", "text", PICTURE}
            or obs.dialog and e.role in {"button", "link"}):
        return "I can only double-click a named item or a control that can safely take two presses."
    single_press = any(ANSWERS.match(said) or SINGLE_PRESS.match(said) for said in map(undecorated, (e.name, action.text)))
    if single_press or _by_click(e, obs, action.text):
        return "That control calls for a single click, with approval when required."
    return ""


def _by_return(e: Element | None, obs: Observation) -> str:
    """Return in a message field sends it, on a button it presses that."""
    if e is None:
        return _by_click(None, obs) if obs.dialog else ""
    if not e.editable:
        return _by_click(e, obs)
    unnamed = e.role == "textarea" and not e.name.strip()
    return "This may send it." if unnamed or MESSAGE_FIELD.search(plain(e.name)) else ""
