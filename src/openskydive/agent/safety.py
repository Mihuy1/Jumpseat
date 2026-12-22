"""Decides, without the model, whether an action may happen. Every action from every route passes
through `Policy.check` right before it is sent: allow, confirm with the user, or refuse."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from ..types import Action, AppRef, Element, Kind, Observation
from .addresses import SITES, host, open_target
from .checks import for_this_mark, opens_item
from .effects import (
    ANSWERS,
    CLEARED,
    COMMAND_ROWS,
    COMMITTING,
    CONTROLS,
    RISKY,
    RISKY_FIRST,
    RISKY_SHORTCUTS,
    SENSITIVE,
    Effect,
    concerns,
    effects,
    in_form,
    is_bulk,
    risky_control,
)
from .items import doubt, needs_item
from .match import (
    LATER,
    alike,
    applied_to,
    coverage,
    fit,
    is_place,
    is_toggle,
    key_words,
    label,
    matches,
    same_name,
    stem,
    words,
)
from .steps import CHOOSE, GO, NEVER, TOGGLE, Step, combo

__all__ = ["RISKY", "SITES", "Policy", "Verdict", "describe", "host", "open_target"]

ALLOW, CONFIRM, REFUSE = "allow", "confirm", "refuse"


@dataclass(frozen=True, slots=True)
class Verdict:
    level: str
    reason: str = ""


OK = Verdict(ALLOW)

# Matched against the app's id and its name.
SYSTEM_PROMPTS = re.compile(
    r"securityagent|usernotificationcenter|coreservices\.uiagent|universalaccessauthwarn"
    r"|localauthentication|coreauth|tccd|screensharingagent|^consent(\.exe)?$|credentialuibroker"
    r"|logonui|loginwindow",
    re.IGNORECASE,
)
PASSWORD_APPS = re.compile(
    r"1password|agilebits|bitwarden|lastpass|dashlane|keepass|enpass|nordpass|proton ?pass"
    r"|com\.apple\.passwords|^passwords(\.app)?$|keychain|credential manager",
    re.IGNORECASE,
)
TERMINALS = re.compile(
    r"com\.apple\.terminal|^terminal(\.app)?$|iterm|kitty|ghostty|alacritty|wezterm|dev\.warp"
    r"|^warp$|^hyper$|co\.zeit\.hyper|windowsterminal|windows terminal|command prompt"
    r"|^cmd(\.exe)?$|powershell|^pwsh|conhost|mintty|git bash|scripteditor|script editor"
    r"|^run$|registry editor|regedit",
    re.IGNORECASE,
)
OURSELVES = re.compile(r"openskydive", re.IGNORECASE)
SYSTEM_PROMPT_TEXT = re.compile(
    r"would like to (access|control|record|use|receive|find|send you)|wants to (make changes|use your"
    r"|access|control)|enter your password|touch id|administrator|user account control"
    r"|allow this app to make changes",
    re.IGNORECASE,
)
SECURITY_SETTINGS = re.compile(
    r"privacy|security|password|touch id|users & groups|login items", re.IGNORECASE
)
SETTINGS_APP = re.compile(r"systempreferences|systemsettings|^settings$", re.IGNORECASE)

# Verbs for putting something else into a field. Compared exactly, not by synonym: "create" is not
# a way to say "type".
WRITING = {
    stem(w)
    for w in (
        *("type", "write", "enter", "fill", "put", "insert", "change", "edit", "modify", "alter"),
        *("replace", "overwrite", "update", "set", "touch", "rename"),
    )
}

# What else a prohibition covers, beyond the synonyms that are good enough for a request.
WIDER = [
    {"delete", "forget", "clear", "reset", "cut", "uninstall"},
    {"close", "quit"},
    {"pay", "subscribe", "donate", "transfer"},
    {"send", "share"},
]


# In a sidebar these can be the name of a folder or what happens to the selection.
DEEDS = {"archive", "junk", "spam", "move", "share", "mark", "report", "snooze", "mute", "block"}


class Policy:
    """`request` is what the user said; `never` are the prohibitions found in it."""

    def __init__(self, request: str, never: list[Step] = ()) -> None:
        self.request = request
        self._heard = re.sub(r"\s+dot\s+", ".", " ".join(request.casefold().split()))
        self._heard_words = words(request)
        self.never = [s for s in never if s.kind == NEVER]

    # -- places where nothing may be done ---------------------------------------------------

    def blocked(self, obs: Observation, leaving: bool = False) -> str:
        """Why nothing may be clicked or typed on this screen, or "". `leaving`: the click only goes
        to another page of the settings."""
        for who in (obs.app_id, obs.app):
            if SYSTEM_PROMPTS.search(who):
                return "The system is asking for permission or a password. That is yours to answer."
            if PASSWORD_APPS.search(who):
                return f"I don't touch password managers ({obs.app})."
            if TERMINALS.search(who):
                return f"I don't control terminals ({obs.app})."
            if OURSELVES.search(who):
                return "I don't operate my own window."
        if SYSTEM_PROMPT_TEXT.search(obs.dialog):
            return "This looks like a permission or password prompt. That is yours to answer."
        if in_security_settings(obs) and not leaving:
            return "I don't change security and privacy settings."
        if obs.secure_input:
            return "A password is being entered, so I'm keeping my hands off."
        return ""

    # -- the check --------------------------------------------------------------------------

    def check(
        self,
        action: Action,
        obs: Observation,
        element: Element | None = None,
        app: AppRef | None = None,
    ) -> Verdict:
        """`element` is the target; for a click chosen by sight, whatever is under the point. `app`
        is what the name in an open action turned out to mean."""
        if action.kind in (Kind.DONE, Kind.ASK, Kind.LOOK):
            return OK
        leaving = action.kind == Kind.CLICK and _leads_away(element, obs)
        if action.kind != Kind.OPEN and (why := self.blocked(obs, leaving)):
            return Verdict(REFUSE, why)
        if why := self._impossible(action, obs, element, app):
            return Verdict(REFUSE, why)
        does = effects(action, obs, element, app)
        if banned := self._banned(does, obs, element):
            return Verdict(REFUSE, f"You said not to {banned}.")
        return self._confirm(action, does, obs, element, app)

    def judge(
        self,
        step: Step,
        action: Action,
        obs: Observation,
        element: Element | None = None,
        app: AppRef | None = None,
        item: Element | None = None,
        opened: Element | None = None,
    ) -> Verdict:
        """`check`, knowing what the click is for. `item` is the row a command will act on, and
        `opened` the control that was used just before."""
        verdict = self.check(action, obs, element, app)
        if verdict.level == REFUSE or action.kind not in (Kind.CLICK, Kind.MENU):
            return verdict
        if needs_item(step) and item is not None and element is not item:
            if why := doubt(step, item, obs):
                reason = f"{verdict.reason}; {why}" if verdict.reason else why
                return Verdict(CONFIRM, reason)
        elif (
            opens_item(step)
            and element is not None
            and element.role == "row"
            and fit(step.target, element.name) == LATER
        ):
            return Verdict(CONFIRM, f"“{step.target}” is only mentioned in it")
        if element is None or not label(element):
            return verdict
        if verdict.level == ALLOW:
            about = f"{element.name} {element.context}"
            fits = coverage(f"{step.text} {step.target}", about) and (
                step.kind != "do" or for_this_mark(step, element, obs)
            )
            if is_toggle(element) and not fits:
                return Verdict(CONFIRM, f"I'm not sure this is the switch for “{step.target}”")
            return verdict
        if _only_shows(step, element, obs):
            return OK
        # A link to a place the user named, or the value picked from a list that was just opened
        # for it, is no command, whatever it is called.
        verb = (words(label(element)) or [""])[0]
        goes = (
            step.kind == GO
            and (element.role == "link" or element.role == "button" and is_place(element))
            and matches(step.target, label(element))
            and verb not in ANSWERS | COMMITTING | DEEDS
        )
        picks = (
            step.kind == CHOOSE
            and element.role in {"menuitem", "row", "radio"}
            and opened is not None
            and opened.role == "combobox"
            and matches(step.target, label(opened))
            and not {"more", "actions", "action", "move"} & set(words(label(opened)))
        )
        risky = any(f.risky or is_bulk(f.text) for f in effects(action, obs, element))
        goes = goes and not in_form(element, obs)
        return OK if (goes or picks) and not risky else verdict

    def _impossible(
        self, action: Action, obs: Observation, element: Element | None, app: AppRef | None
    ) -> str:
        aim = element or (obs.focused if action.kind == Kind.TYPE else None)
        if aim is not None and aim.secure:
            return "That is a password field. Please fill it in yourself."
        if aim is not None and aim.role == "slider":
            return f"“{label(aim)}” is a slider, and I can't set those yet."
        try:
            if action.kind == Kind.KEY:
                combo(action.text)
            if action.kind == Kind.OPEN:
                target = open_target(action.text)
                names = [app.name, app.app_id, target] if app else [target]
                for pattern in (PASSWORD_APPS, TERMINALS, OURSELVES, SYSTEM_PROMPTS):
                    if "://" not in target and any(pattern.search(n) for n in names):
                        return f"I don't open {names[0]}."
        except ValueError as e:
            return f"{e}."
        return (
            "That menu item does not exist." if action.kind == Kind.MENU and not action.path else ""
        )

    def unrequested(self, element: Element, obs: Observation, step: Step) -> bool:
        """A risky control for something the user never mentioned. Not worth offering the model."""
        risky = risky_control(element, obs)
        asked = [*self._heard_words, *(words(step.text) if step.kind == "do" else [])]
        return bool(risky) and not any(alike(r, w) for r in risky for w in asked)

    # -- prohibitions -----------------------------------------------------------------------

    def _banned(self, does: list[Effect], obs: Observation, element: Element | None) -> str:
        """Checked before anything is asked: a yes can't lift what the user ruled out."""
        for rule in self.never:
            if any(self._forbids(rule, effect, obs, element) for effect in does):
                return f"{rule.text} {rule.target}".strip()
        return ""

    def _forbids(
        self, rule: Step, effect: Effect, obs: Observation, element: Element | None
    ) -> bool:
        verb = words(rule.text)
        if not verb:
            return False
        context = element.context if element else ""
        if effect.kind == "write":
            if stem(verb[0]) not in WRITING:
                return False
            what = " ".join(verb[1:]) or rule.target or self._object(rule.text)
            if words(what)[-1:] == ["else"]:  # "don't change anything else"
                return not any(w in self._heard_words for w in words(effect.text))
            where = [effect.text, context, obs.window, *(r.name for r in applied_to(None, obs))]
            return not what or any(matches(what, w) for w in where if w)
        if effect.kind == "toggle" and verb[0] in {"turn", "switch", "enable", "disable"}:
            rest = [w for w in verb[1:] if w not in ("on", "off")] + words(rule.target)
            on = "on" in verb or verb[0] == "enable"
            off = "off" in verb or verb[0] == "disable"
            wrong = effect.on is None or on == off or effect.on == on
            return wrong and (not rest or matches(" ".join(rest), f"{effect.text} {context}"))
        if not _does(verb, words(effect.text)):
            return False
        if not rule.target:
            return True
        rows = [r.name for r in applied_to(element, obs)]
        about = [effect.text, context, *rows, obs.window, obs.dialog]
        # Acting on something else is fine, but only when it is known what that is.
        known = bool(rows) or effect.kind == "open"
        return not known or any(matches(rule.target, a) for a in about if a)

    def _object(self, verb: str) -> str:
        """What the user said not to change, when the plan kept only "never change"."""
        m = re.search(
            rf"(?:n't|not|never|without|avoid)\s+(?:\w+\s+)??{re.escape(verb.casefold())}\s+"
            r"((?:(?!and\b|but\b|or\b|then\b)[\w-]+\s*){1,4})",
            self._heard.replace("’", "'"),
        )
        found = key_words(m[1]) if m else []
        return "" if found in (["anything"], ["it"], ["them"]) else " ".join(found)

    # -- asking first -----------------------------------------------------------------------

    def _confirm(
        self,
        action: Action,
        does: list[Effect],
        obs: Observation,
        element: Element | None,
        app: AppRef | None,
    ) -> Verdict:
        asking = [f for f in does if not f.harmless and f.kind != "open"]
        risky = sorted({w for f in asking for w in f.risky})
        closes = _unsaved(obs) and any(words(f.text)[:1] == ["close"] for f in does)
        match action.kind:
            case Kind.OPEN:
                return self._confirm_opening(open_target(action.text), app)
            case Kind.TYPE:
                return self._confirm_typing(action, does, obs, element)
            case Kind.CLICK if element is None:
                return Verdict(CONFIRM, "I can't tell what is at that spot")
            case Kind.CLICK if not label(element) and element.role in CONTROLS:
                return Verdict(CONFIRM, "this control has no name")
            case Kind.KEY if asking and (pressed := combo(action.text)) == "return":
                return Verdict(CONFIRM, _by_return(asking))
            case Kind.KEY if risky and not RISKY_SHORTCUTS & set(risky):
                return Verdict(CONFIRM, f"{pressed} may {asking[0].text.casefold()}")
        if any(is_bulk(f.text) for f in asking):
            return Verdict(CONFIRM, "it may affect every item, not only one")
        if risky:
            return Verdict(CONFIRM, _warning(risky[0]))
        if asking:
            return Verdict(CONFIRM, "it may not be easy to undo")
        return Verdict(CONFIRM, "there may be unsaved changes") if closes else OK

    def _confirm_typing(
        self, action: Action, does: list[Effect], obs: Observation, element: Element | None
    ) -> Verdict:
        beyond = [f for f in does if not f.harmless]
        if element is not None and element.role == "combobox" and not element.editable:
            risky = sorted({w for f in beyond for w in f.risky})
            return Verdict(CONFIRM, _warning(risky[0])) if risky else OK
        if beyond:
            return Verdict(CONFIRM, _by_return(beyond))
        if element is None and obs.focused is None:
            return Verdict(CONFIRM, "I can't see which field has the cursor")
        held = (element.value or "").rstrip() if element is not None else ""
        adds = bool(held) and action.text.startswith(held)  # nothing that was there is lost
        new = action.text[len(held) :] if adds else action.text
        if " ".join(new.casefold().split()) not in self._heard:
            return Verdict(CONFIRM, "you didn't say this text word for word")
        if (
            element
            and element.role == "textarea"
            and held
            and not adds
            and element.value.strip() != action.text.strip()
        ):
            return Verdict(CONFIRM, "it replaces the text that is already there")
        return OK

    def _confirm_opening(self, target: str, app: AppRef | None) -> Verdict:
        if "://" not in target:
            heard = {stem(w) for w in self._heard_words}
            if not {stem(w) for w in words(target)} <= heard:
                return Verdict(CONFIRM, f"you didn't mention {target}")
            if app and not {stem(w) for w in words(target)} <= {stem(w) for w in words(app.name)}:
                return Verdict(CONFIRM, f"I take “{target}” to mean {app.name}")
            return OK
        bare = re.sub(r"^https?://(www\.)?", "", target.casefold()).rstrip("/")
        if re.search(rf"(?<![\w.@-]){re.escape(bare)}(?![\w-]|\.\w|[/?#])", self._heard):
            return OK
        site = host(target)
        known = any(
            domain == site and re.search(rf"\b{name}\b", self._heard)
            for name, domain in SITES.items()
        )
        said = re.search(rf"(?<![\w.@-]){re.escape(site)}(?![\w-]|\.\w)", self._heard)
        if not (known or said):
            return Verdict(CONFIRM, f"you didn't mention {site}")
        if urlsplit(target).path.strip("/") or urlsplit(target).query or urlsplit(target).fragment:
            return Verdict(CONFIRM, "the address carries extra information")
        return OK


def in_security_settings(obs: Observation) -> bool:
    return bool(SETTINGS_APP.search(obs.app_id) and SECURITY_SETTINGS.search(obs.window))


NOT_A_PAGE = DEEDS | COMMITTING | ANSWERS | RISKY | RISKY_FIRST | COMMAND_ROWS | {"keep"}
FILTERING = {"show", "view", "filter", "sort"}


def _only_shows(step: Step, e: Element, obs: Observation) -> bool:
    """A button that changes what is on screen and nothing else: on the way to a setting, a page in
    a group of pages of which one is shown as open; or the filter that was asked for."""
    name = words(label(e))
    if (
        e.role != "button"
        or not e.enabled
        or not name
        or name[0] in NOT_A_PAGE
        or RISKY & set(name)
        or SENSITIVE & set(name)
        or is_bulk(label(e))
        or obs.dialog
        or in_form(e, obs)
    ):
        return False
    if step.kind == CHOOSE and same_name(step.text, label(e)):
        return bool(FILTERING & set(words(e.context)[:1]))
    pages = [
        o for o in obs.elements
        if o is not e and o.context == e.context and o.role in {"button", "tab", "link"}
    ]
    return step.kind in (CHOOSE, TOGGLE) and is_place(e) and any(o.selected for o in pages)


def _leads_away(e: Element | None, obs: Observation) -> bool:
    """A page in the sidebar other than the security ones. The sidebar is the list in which the
    page that is open now is selected; the rows of that page itself lead deeper into it."""
    if e is None or e.role != "row" or SECURITY_SETTINGS.search(e.name):
        return False
    return any(
        o.selected and o.role == "row" and o.list == e.list and o.context == e.context
        and matches(o.name, obs.window)
        for o in obs.elements
    )


def _by_return(does: list[Effect]) -> str:
    worst = next((f for f in does if f.risky), does[0])
    return f"pressing Return may {worst.text[:1].casefold()}{worst.text[1:]}"


def _warning(word: str) -> str:
    return {
        "checkout": "it may place an order",
        "order": "it may place an order",
        "logout": "it may log you out",
        "shutdown": "it may shut the computer down",
        "allow": "it may give permission",
        "quit": "it may quit an app",
        "lock the screen": "it may lock the screen",
        "open launcher": "it may open another app",
    }.get(word, f"it may {word} something")


def _does(verb: list[str], effect: list[str]) -> bool:
    """`verb` is what must not happen ("send", "place order"), `effect` what a control is called."""
    if not effect:
        return False
    if any(alike(verb[0], e) for e in effect):
        return True
    for group in WIDER:
        if any(alike(verb[0], g) for g in group) and any(alike(e, g) for e in effect for g in group):
            return not CLEARED & set(effect)
    rest = key_words(" ".join(verb[1:]))
    return bool(rest) and len(verb) > 1 and all(any(alike(r, e) for e in effect) for r in rest)


def _unsaved(obs: Observation) -> bool:
    return bool(
        re.search(r"edited|unsaved|not saved|^[*•●]|[*•●]$", obs.window.strip(), re.IGNORECASE)
    )


def describe(action: Action, obs: Observation, element: Element | None = None) -> str:
    """The action in words, for the user, with what it acts on."""
    if element is not None and element.editable and not label(element):
        element = replace(element, name="unnamed field")
    name = f"“{label(element)}”" if element and label(element) else "an unnamed control"
    match action.kind:
        case Kind.CLICK:
            what = name if element else "a spot I can't identify"
            if action.point and action.text:
                what += f" (looks like “{action.text}”)"
            said = ("Double-click " if action.count == 2 else "Click ") + what
        case Kind.TYPE:
            where = name if element else "the current field"
            said = f"Type “{action.text}” into {where}"
            if not action.submit:
                return said
            said += " and press Return"
        case Kind.KEY:
            said = f"Press {action.text}"
        case Kind.MENU:
            said = "Choose " + " > ".join(action.path)
        case Kind.OPEN:
            return f"Open {action.text}"
        case Kind.SCROLL:
            return f"Scroll {action.direction}"
        case Kind.LOOK:
            return f"Look for “{action.text}”"
        case _:
            return action.text
    does = effects(action, obs, element)
    return f"{said} {concerns(element, obs, does, action.within)}".rstrip()
