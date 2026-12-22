"""The user's own list of apps and websites to stay out of, `[never]` in the settings. It comes on
top of what is blocked for everyone, and can't switch that off."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from .types import Address, Observation

LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", re.ASCII)
SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:(?!\d)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Never:
    """`app` and `site` return the entry that matches, as the user wrote it, or ""."""

    apps: tuple[str, ...] = ()
    sites: tuple[str, ...] = ()
    file: str = field(default="your settings", compare=False)  # where the list is, for the user

    def __bool__(self) -> bool:
        return bool(self.apps or self.sites)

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
