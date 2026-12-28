"""Which one website a Request names. Offline only: never opens anything.

The counterpart of app_intents.target() for `open_site`. Names come from sites.json, with common
Finnish and Swedish case endings; a written or spoken domain also counts.
"""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

NAMES = Path(__file__).with_name("sites.json")
TLDS = "com|org|net|fi|se|io|dev|edu|gov|co|uk|de|app|ai|tv|nu|eu|info|me|ax|no|dk|ee"
SPOKEN_DOT = re.compile(r"\s*\b(?:dot|punkt|piste)\b\s*")
DOMAIN = re.compile(
    r"(?<![\w.-])(?:www\.)?((?:[a-z0-9åäö](?:[a-z0-9åäö-]*[a-z0-9åäö])?\.)+"
    rf"(?:{TLDS}))(?![a-z0-9åäö])"
)
ENDING = (
    "(?:iin|in|ii|i|n|een|en|aan|an|ään|oon|uun|yyn|ön|lle|ille|lla|llä|illa|sta|stä|ista|istä"
    "|ssa|ssä|hin|hun|han|hen|ia|iä|a|ä|ta|tä|s)(?:kin)?"
)


@lru_cache(maxsize=1)
def _patterns():
    """(pattern, domain), longest name first, so "Google Maps" is not also "Google"."""
    names = json.loads(NAMES.read_text())
    pairs = sorted(
        ((alias, domain) for domain, aliases in names.items() for alias in aliases),
        key=lambda pair: -len(pair[0]),
    )
    result = []
    for alias, domain in pairs:
        body = r"[\s-]*".join(map(re.escape, alias.split()))
        # A two-letter name takes an ending only after a colon, as in "VR:n".
        colon = "[:'’]" if len(alias) <= 2 else "[:'’]?"
        result.append((re.compile(rf"(?<!\w){body}(?:{colon}{ENDING})?(?!\w)"), domain))
    return result


def site_target(text):
    """The domain of the only site in the Request, or None when there is none or more than one."""
    rest = unicodedata.normalize("NFC", text).casefold()
    rest = SPOKEN_DOT.sub(".", rest)
    found = set()
    for match in DOMAIN.finditer(rest):
        found.add(match[1])
    rest = DOMAIN.sub(" | ", rest)
    for pattern, domain in _patterns():
        rest, count = pattern.subn(" | ", rest)
        if count:
            found.add(domain)
    return found.pop() if len(found) == 1 else None
