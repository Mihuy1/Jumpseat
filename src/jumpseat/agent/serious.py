"""Which words of a control or dialog mean a Serious action, in English, Finnish and Swedish, whatever language the
Request is in. Written rules only, so never complete."""
from __future__ import annotations

import re
import unicodedata

# One group per kind, for `verb`. The first line is English, where the word itself says it.
SERIOUS = re.compile(
    r"\b(?:(?P<english>send|post|publish|tweet|buy|purchase|pay|donate|transfer|check ?out|order now"
    r"|place (?:(?:your|the|an?|my) )?order|delete|erase|empty (?:the )?(?:trash|bin)|permanently"
    r"|discard|don[’']?t save|shut ?down|restart|reboot)"
    r"|(?P<send>lähetä|lähettää|lähettääksesi|lähetetäänkö|lähetetään|skicka)"
    r"|(?P<publish>julkaise|julkaista|julkaistaanko|julkaistaan|postaa|twiittaa|publicera|posta|tweeta|twittra)"
    r"|(?P<buy>osta|ostaa|ostaaksesi|ostetaanko|ostetaan|(?<!mina )(?<!dina )köp|köpa)"
    r"|(?P<pay>maksa|maksaa|maksaaksesi|maksetaanko|maksetaan|maksamaan|betala)"
    r"|(?P<donate>lahjoita|lahjoittaa|donera|skänk|skänka)"
    r"|(?P<transfer>(?:siirrä|siirtää) (?:rahaa|varoja)|överför|överföra)"
    r"|(?P<order>tilaa nyt|(?:tee|vahvista) tilaus|(?:siirry )?kassalle|beställ|beställa|(?:gå )?till kassan"
    r"|lägg (?:din )?beställning(?:en)?|slutför köp(?:et)?|viimeistele tilaus)"
    # “Poista” and “ta bort” are also used for turning something off.
    r"|(?P<delete>remove (?:my |your |this |the )?account|(?:poista|poistaa|poistaaksesi|poistetaanko|poistetaan)"
    r"(?! (?:käytöstä|mykistys|valinta|valinnat|suodatin|suodattimet|esto|kiinnitys))"
    r"|radera|ta bort(?! (?:filter|filtret|markeringen)))"
    r"|(?P<trash>(?:tyhjennä|tyhjentää|tyhjennetäänkö) roskakori|töm papperskorgen)"
    r"|(?P<forever>pysyvästi|lopullisesti)"
    r"|(?P<discard>hylkää (?:muutokset|luonnos)|älä tallenna|kasta (?:utkast|utkastet|ändringar|ändringarna)"
    r"|förkasta|spara inte)"
    # Alone, or about the computer: “Sammuta ilmoitukset” and “Stäng av ljudet” are only switches.
    r"|(?P<shutdown>(?:sammuta|sammutetaanko|stäng av)(?= (?:tietokone|mac|datorn|dator)|[\W]*$))"
    r"|(?P<restart>käynnistä uudelleen|käynnistetäänkö uudelleen|uudelleenkäynnistä|starta om))\b",
    re.IGNORECASE,
)
_DOES = {"send": "send something", "publish": "publish something", "buy": "buy something", "pay": "pay something",
         "donate": "donate something", "transfer": "transfer something", "order": "place an order",
         "delete": "delete something", "trash": "empty the trash", "forever": "delete it for good",
         "discard": "lose unsaved changes", "shutdown": "shut down", "restart": "restart it"}

# These only send something when there is something written to send.
ANSWERS = re.compile(r"\b(reply|comment|submit|answer|vastaa|kommentoi|svara|kommentera)\b", re.IGNORECASE)

_YES = (r"yes|ok|okay|confirm|continue|proceed|agree|accept|done|i[’']?m sure|i am sure"
        r"|kyllä|okei|vahvista|jatka|hyväksy|valmis|olen varma"
        r"|ja|okej|bekräfta|fortsätt|godkänn|acceptera|klar|klart|jag är säker")
# These say nothing themselves; what they agree to is in the text around them.
AGREES = re.compile(rf"(?:(?:{_YES})\b[\s,.!]*)*", re.IGNORECASE)

MESSAGE_FIELD = re.compile(
    r"\b(i?message|comment|reply|respond|tweet|post|chat|happening|write (?:a|to|something)"
    r"|viesti|kommentti|vastaus|twiitti|meddelande|kommentar|svar|inlägg)\b",
    re.IGNORECASE,
)

# What may stand before the word in a long name that tells what pressing it does.
_LEAD = re.compile(
    r"(?<!\w)(?:yes|ok|okay|please|sure|really|now|confirm(?: and)?|continue (?:and|to)|proceed to|go ahead and"
    r"|(?:click|tap|press)(?: here)? (?:to|and)|i (?:really )?(?:want|would like) to|i[’']d like to"
    r"|kyllä|haluan|(?:klikkaa|napsauta|paina) tästä|(?:vahvista|jatka) ja|varmasti"
    r"|ja|jag vill|(?:klicka|tryck)(?: här)? för att|(?:bekräfta|fortsätt) och|verkligen)\W*$",
    re.IGNORECASE,
)
# A conjunction can introduce another Action on either a button or a link.
_JOIN = re.compile(r"(?<!\w)(?:and|then|&|ja|och|sedan)$", re.IGNORECASE)
_PART = re.compile(r"(?:[,.;:!?|()\[\]—–]|\s-)$", re.IGNORECASE)
# A name that explains or shows something rather than doing it.
INSTRUCTION = re.compile(r"\W*(?:how to|miten|kuinka|hur man)\b", re.IGNORECASE)
HEADLINE = re.compile(
    r"\W*(?:how|why|guide|tutorial|watch|play video|kuinka|miten|miksi|näin|opas|hur|varför|så)\b",
    re.IGNORECASE,
)
# What a long link does something to. Without one, a first word such as “Post” or “Transfer” is often a headline’s noun.
_OBJECT = re.compile(
    r"\W*(?:a|an|the|this|that|these|those|my|your|our|all|everything|it|them|now|money|account|message|e-?mail"
    r"|comment|file|files|data|profile|order|draft"
    r"|tämä\w*|nämä|kaikki|nyt|rahaa|tili\w*|viesti\w*|tiedosto\w*|tilau\w*"
    r"|den|det|detta|denna|dessa|din|ditt|dina|min|mitt|mina|alla|nu|konto|kontot|meddelande\w*|fil|filen|filer"
    r"|pengar)\b",
    re.IGNORECASE,
)
# Such as an icon or a bullet. A quotation mark, "#" or "@" says something about the words after it.
_DECORATION = re.compile(r"""^[^\w"'“”„‘’«»#@]+""")
_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)


def plain(text: str) -> str:
    """With letters such as “ä” as one character each and single spaces, as the rules are written."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def undecorated(text: str) -> str:
    return _DECORATION.sub("", plain(text))


def serious(text: str) -> re.Match[str] | None:
    return SERIOUS.search(plain(text))


def verb(found: re.Match[str]) -> str:
    """What it may do, after “This may”."""
    if found.lastgroup != "english":
        return _DOES[found.lastgroup or ""]
    word = found[0].casefold().replace("’", "'")
    return {"permanently": "delete it for good", "don't save": "lose unsaved changes",
            "discard": "lose unsaved changes", "checkout": "place an order",
            "check out": "place an order", "order now": "place an order",
            "restart": "restart it"}.get(word, word if " " in word else f"{word} something")


def told_to(words: re.Pattern[str], label: str, *, strict: bool, needs_object: bool = False) -> re.Match[str] | None:
    """Where a long name says that pressing it does one of `words`: at its start, after a conjunction,
    or after words such as “Yes,” or “Click here to”. `strict`, for what may be a headline: not after a comma or colon.
    `needs_object`, only when strict: without such words it must also say to what."""
    text = undecorated(_URL.sub(" ", label))
    if HEADLINE.match(text):
        return None
    for found in words.finditer(text):
        before, led = text[:found.start()].rstrip(), False
        while before and not _JOIN.search(before) and (strict or not _PART.search(before)):
            if not (lead := _LEAD.search(before)):
                break
            before, led = before[:lead.start()].rstrip(), True
        if before and not _JOIN.search(before) and (strict or not _PART.search(before)):
            continue
        if (not (strict and needs_object) or led or " " in found[0] or found.lastgroup == "forever"
                or found[0].casefold() == "permanently" or _OBJECT.match(text, found.end())):
            return found
    return None
