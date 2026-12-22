"""The user's own list of apps and websites to stay out of, `[never]` in the settings. It comes on
top of what is blocked for everyone, and can't switch that off."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import unquote, urlsplit

from .types import Address, Observation

LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", re.ASCII)
# In front of a country: mybank.co.uk.
SECOND = {"ac", "co", "com", "edu", "go", "gob", "gouv", "gov", "gv", "ltd", "ne", "net", "nom", "or",
          "org", "plc", "sch"}
# Every customer has an address of their own under these.
HOSTS = {"azurewebsites.net", "blogspot.com", "firebaseapp.com", "github.io", "gitlab.io",
         "herokuapp.com", "myshopify.com", "netlify.app", "notion.site", "pages.dev", "substack.com",
         "tumblr.com", "vercel.app", "web.app", "wordpress.com", "workers.dev"}
# One name for many services: blocking mail.google.com must not hide every Google search.
FAMILIES = {"amazon", "apple", "google", "live", "microsoft", "office", "yahoo"}
SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:(?!\d)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Never:
    """`app` and `site` return the entry that matches, as the user wrote it, or ""."""

    apps: tuple[str, ...] = ()
    sites: tuple[str, ...] = ()
    file: str = field(default="your settings", compare=False)  # where the list is, for the user
    tab_words: tuple[str, ...] = ()  # hide tabs only

    def __bool__(self) -> bool:
        return bool(self.apps or self.sites or self.tab_words)

    def app(self, *names: str) -> str:
        """Any of the names and ids an app goes by. Only a whole one counts."""
        known = {plain_app(n) for n in names} - {""}
        return next((entry for entry in self.apps if plain_app(entry) in known), "")

    def site(self, address: str) -> str:
        """The site itself and everything under it: www.mybank.example, login.mybank.example."""
        hosts = [found for text in _websites(address) if (found := site_host(text))]
        for entry in self.sites if hosts else ():
            blocked = site_host(entry)
            if blocked and any(h == blocked or h.endswith(f".{blocked}") for h in hosts):
                return entry
        return ""

    def place(self, obs: Observation) -> str:
        """Why this window is off limits, for the user, or ""."""
        entry = self.app(obs.app, obs.app_id, *obs.app_names)
        for address in (obs.url, *obs.addresses):
            entry = entry or self.site(address)
        if entry:
            return self.says(entry)
        if self.sites and obs.address is Address.UNREADABLE:
            return ("I can’t tell which website is open in this window, so it could be one you "
                    "blocked, and I stay out of it. Reloading the page may help. "
                    f"Your list is under [never] in {self.file}.")
        return ""

    def tab(self, name: str) -> bool:
        """Whether a tab with this name is, or may be, one of a blocked site."""
        said = words(name)
        return any(all(_has(said, part) for part in parts) for parts in
                   (*map(_site_parts, self.sites), *((words(w),) for w in self.tab_words))
                   if parts)

    def says(self, entry: str) -> str:
        return (f"“{entry}” is on your own list of blocked apps and sites, so I stay out of it. "
                f"The list is under [never] in {self.file}.")


def plain_app(name: str) -> str:
    """Without what can't be seen: WhatsApp has an invisible character in its name."""
    name = unicodedata.normalize("NFKC", name)
    name = "".join(c for c in name if unicodedata.category(c) != "Cf")
    return " ".join(name.casefold().split()).removesuffix(".app")


def site_host(text: str) -> str:
    """The host in an address, with or without https://, in the form browsers send: small letters,
    xn-- for others than a to z, no port, no www. "" when there is none."""
    text = text.strip()
    try:
        full = re.match(r"[a-z][a-z0-9+.-]*://", text, re.IGNORECASE)
        parts = urlsplit(text if full else f"//{text}")
        host = parts.hostname or ""
    except ValueError:
        return ""
    if parts.scheme not in ("", "http", "https"):
        return ""
    host = unicodedata.normalize("NFKC", host.replace("。", ".")).lower().removesuffix(".")
    labels = [_ascii(label) for label in host.split(".")]
    if not all(LABEL.fullmatch(label) for label in labels):
        return ""
    if labels[0] == "www" and len(labels) > 2:
        del labels[0]
    return ".".join(labels)


def words(text: str) -> tuple[str, ...]:
    """Small letters without accents, split at everything that is not a letter or a digit."""
    out = []
    for c in text:
        kind = unicodedata.category(c)
        if c.isalnum():
            c = unicodedata.normalize("NFKD", c)
        elif kind != "Cf" and kind[0] != "M":
            c = " "
        out += [x for x in c if not "\u0300" <= x <= "\u036f" and unicodedata.category(x) != "Cf"]
    return tuple("".join(out).casefold().split())


def _has(said: tuple[str, ...], wanted: tuple[str, ...]) -> bool:
    """The same words in a row. Longer names also when only the spaces differ, because addresses have
    none: mybank and "My Bank". With short ones that would be chance: "ing" and "in G major"."""
    whole = "".join(wanted)
    for start in range(len(said)):
        if said[start:start + len(wanted)] == wanted:
            return True
        joined = ""
        for word in said[start:]:
            joined += word
            if len(joined) >= len(whole):
                break
        if joined == whole and len(whole) >= 5:
            return True
    return False


@lru_cache
def _site_parts(site: str) -> tuple[tuple[str, ...], ...]:
    """What the name of a tab must have in it to be taken for this site: "mybank" for
    login.mybank.example and mybank.co.uk. () when nothing can be said, as for 192.168.1.1."""
    labels = site_host(site).split(".")
    if all(label.isdigit() for label in labels):
        return ()
    two = len(labels) > 2 and (".".join(labels[-2:]) in HOSTS
                               or len(labels[-1]) == 2 and labels[-2] in SECOND)
    labels = labels[:-2 if two else -1] or labels
    parts = [words(_unicode(label)) for label in labels]
    if labels[-1] in FAMILIES and len(labels) > 1:
        return tuple(parts)
    return (parts[-1],) if parts[-1] else ()


def _unicode(label: str) -> str:
    if not label.startswith("xn--"):
        return label
    try:
        return label[4:].encode().decode("punycode")
    except UnicodeError:
        return label


def _ascii(label: str) -> str:
    if label.isascii():
        return label
    if not all(c.isalnum() or c == "-" or unicodedata.category(c)[0] == "M" for c in label):
        return ""
    return "xn--" + label.encode("punycode").decode()


def _websites(address: str) -> list[str]:
    """An address that isn't a website can still show one: its source, a reader view, a PDF."""
    if SCHEME.match(address) and not re.match(r"https?:", address, re.IGNORECASE):
        return re.findall(r"https?://[^\s\"'<>]+", unquote(address), re.IGNORECASE)
    return [address]
