"""App names and web addresses: what people say, and what may be opened."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

# What people call a site, when that is not its domain name.
SITES = {
    "youtube": "youtube.com",
    "gmail": "mail.google.com",
    "google": "google.com",
    "wikipedia": "wikipedia.org",
    "github": "github.com",
    "reddit": "reddit.com",
    "amazon": "amazon.com",
    "google maps": "maps.google.com",
    "twitter": "x.com",
    "facebook": "facebook.com",
    "instagram": "instagram.com",
    "linkedin": "linkedin.com",
    "hacker news": "news.ycombinator.com",
    "netflix": "netflix.com",
    "google docs": "docs.google.com",
    "google drive": "drive.google.com",
    "google calendar": "calendar.google.com",
    "duckduckgo": "duckduckgo.com",
}
FILE_ENDINGS = re.compile(
    r"\.(txt|pdf|docx?|xlsx?|pptx?|pages|numbers|key|csv|md|jpe?g|png|gif|zip|dmg|pkg|exe|msi|bat"
    r"|sh|py|js|command|scpt|html?)$",
    re.IGNORECASE,
)
DOMAIN = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}(?::\d{1,5})?(?:[/?#]\S*)?", re.IGNORECASE
)


def open_target(spoken: str) -> str:
    """An app name or an http(s) URL. ValueError for anything else: files, paths, other schemes."""
    text = spoken.strip().strip("\"'").rstrip(".")
    text = re.sub(r"\s+dot\s+", ".", text, flags=re.IGNORECASE)
    if re.match(r"https?://", text, re.IGNORECASE):
        url = text
    elif DOMAIN.fullmatch(text) and not FILE_ENDINGS.search(text.partition("/")[0]):
        url = "https://" + text
    else:
        if (
            not text
            or len(text) > 60
            or re.search(r"[/\\:<>|*?\x00-\x1f]|^[-.~]", text)
            or FILE_ENDINGS.search(text)
        ):
            raise ValueError(f"{spoken!r} is neither an app name nor a web address")
        return text
    try:
        parts = urlsplit(url)
        bad = not parts.hostname or "@" in parts.netloc or parts.port == 0
    except ValueError:
        bad = True
    if bad or re.search(r"\s|[\x00-\x1f\\]", url):
        raise ValueError(f"{spoken!r} is not a web address I can open")
    return url


def host(url: str) -> str:
    try:
        name = urlsplit(url if "://" in url else "https://" + url).hostname or ""
    except ValueError:
        return ""
    return name.removeprefix("www.")
