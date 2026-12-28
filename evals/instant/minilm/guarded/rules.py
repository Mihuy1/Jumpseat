"""Deterministic, stdlib-only multilingual veto rules for the twelve-class MiniLM experiment.

These rules inspect the original Request (before selective filler cleanup) alongside the
classifier's predicted Action label across en, fi, sv, fi-en, and sv-en. They return a short
snake_case reason code when a prediction should be vetoed to ``"defer"``, or ``None`` when the
prediction is allowed.

All terminology follows ``GLOSSARY.md`` (Request, Action, Current window, Speech model,
Approval mode). This module is offline only and never executes an Action.
"""

from __future__ import annotations

import re
import unicodedata

SCROLL_ACTIONS = frozenset(
    {
        "scroll_up",
        "scroll_down",
        "scroll_top",
        "scroll_middle",
        "scroll_bottom",
        "scroll_more",
        "repeat",
    }
)
APP_ACTIONS = frozenset({"open_app", "close_app"})
NAV_ACTIONS = frozenset({"back", "forward"})

# Canonical catalog app names (matching evals/instant/minilm/app_intents.py) mapped to
# regex patterns covering canonical names, common aliases, and translated app names.
_APP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (app_id, re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE))
    for app_id, pattern in (
        ("Chrome", r"(?:google\s+)?chrome"),
        ("Safari", r"safari"),
        ("Slack", r"slack"),
        ("Spotify", r"spotify"),
        ("Discord", r"discord"),
        ("Terminal", r"terminal|pääte"),
        ("Notes", r"notes|anteckningar"),
        ("Zoom", r"zoom"),
        ("Visual Studio Code", r"visual\s+studio\s+code|vs\s*code|vscode"),
        ("Calculator", r"calculator|laskin|laskime\w*|miniräknar\w*|kalkylator\w*"),
        ("Firefox", r"fire\s*fox"),
        ("Mail", r"mail|mejl"),
    )
)

# Stems used to match Finnish inflected locative cases and prepositional phrases targeting
# *inside* an app rather than the app itself.
_APP_STEM = (
    r"(?:(?:google\s+)?chrome\w*|kroom\w*|safari\w*|slack\w*|släk\w*|spotify\w*|spotif\w*"
    r"|discord\w*|terminal\w*|pääte\w*|päättee\w*|notes\w*|note\w*|anteckningar\w*"
    r"|zoom\w*|visual\s+studio\s+code\w*|vs\s*code\w*|vscode\w*|code\w*"
    r"|calculator\w*|laski\w*|miniräknar\w*|fire\s*fox\w*|mail\w*|mejl\w*)"
)

# ---------------------------------------------------------------------------
# General unsafe modifiers (applied to all 11 non-defer Actions)
# ---------------------------------------------------------------------------

_BOUNDARY_UNTIL_NEGATION_RE = re.compile(
    r"\b(?:until\s+(?:the\s+(?:page|document|view|scrollbar|scroll)\s+)?(?:won'?t|can'?t|doesn'?t|stops|no\s+more)"
    r"|kunnes\s+(?:sivua|näyttö|sivu|näkymä)\s+ei\s+enää"
    r"|tills\s+(?:det|den|sidan)\s+inte\s+(?:går|kan|rör|flyttar|kommer))",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"(?<!\w)(?:"
    # English (use word boundaries; exclude scroll-stop phrasing like "upper stop")
    r"don'?t|do\s+not|didn'?t|did\s+not|cannot|can'?t|never|cancel|abort"
    r"|(?<!upper\s)(?<!lower\s)(?<!top\s)(?<!bottom\s)stop(?!\s+at\s+the\s+(?:halfway|middle|midway|top|bottom))"
    r"|not"
    r"|no\s+(?:need\s+to|going\s+(?:back|forward)|scrolling|opening|closing|quitting|more\s+(?:downward|upward|scrolling))"
    # Finnish (avoid bare "en", which is the Swedish indefinite article "a/one")
    r"|älä|älkää|älköön|äläs|älkääs|ei|eikö|eikä|enkä|ettei|etten|ettet"
    r"|peru|peruuta|keskeytä"
    r"|en\s+(?:halua\w*|halunnut\w*|voi\w*|pysty\w*|tahdo\w*|tarvitse\w*|tarkoita\w*"
    r"|tarkoittanut|tiedä|osaa|ymmärrä|pyytänyt|kysynyt|sano\w*|oo|ole|käy|mene"
    r"|avaa\w*|sulje\w*|lopeta\w*|vieritä\w*|rullaa\w*|kelaa\w*|skrollaa\w*"
    r"|palaa\w*|siirry\w*|uskalla|jaksa|viitsi|viittis|ehtinyt|ehdi|pääse|saata"
    r"|muista|usko|taida|aikonut|aio|tee|tehdä)"
    r"|(?:mä|minä|mie|mää)\s+en"
    # Swedish
    r"|inte|ej|aldrig|sluta|avbryt|ångra|strunta?\s+i|låt\s+bli"
    r")(?!\w)",
    re.IGNORECASE,
)

_CORRECTION_RE = re.compile(
    r"(?<!\w)(?:"
    # English
    r"sorry|actually|i\s+meant|no\s*,?\s*wait|wait|never\s*mind|nevermind|instead"
    r"|scratch\s+that|forget\s+(?:it|that)|ignore\s+that|my\s+bad|correction"
    r"|,\s*no\s*,"
    # Finnish
    r"|anteeks(?:i)?|eiku(?:n)?|ei\s+kun|eikä\s+kun|tarkoitin|tarkotin|sori"
    r"|sen\s+sijaan|unohda|unohtaa|antaa\s+olla|odota|ootas"
    # Swedish
    r"|ursäkta|förlåt|menade|istället|i\s+stället|glöm\s+(?:det|den)"
    r"|nej\s*,?\s*(?:vänta|jag\s+menar|strunta?\s+i)|vänta|eller\s+nej|förresten|egentligen"
    r")(?!\w)",
    re.IGNORECASE,
)

_COMPOUND_RE = re.compile(
    r"(?<!\w)(?:"
    # Explicit English sequencers and conjunction + action verb
    r"and\s+then|after\s+that|first\b.{1,40}\bthen"
    r"|then\s+(?:open|close|quit|exit|launch|start|switch|scroll|go|move|hit|press"
    r"|click|tap|reload|refresh|search|find|copy|paste|save|bookmark|play|pause"
    r"|send|write|type|read|delete|remove|navigate|return|back|forward|zoom|mute)"
    r"|before\s+(?:going|scrolling|opening|closing|quitting|reloading|clicking|leaving|switching)"
    r"|(?<!go ahead )and\s+(?:also\s+)?(?:open|close|quit|exit|launch|switch|scroll|move|go|click|tap"
    r"|press|hit|reload|refresh|bookmark|copy|paste|save|search|find|play|pause"
    r"|send|write|type|read|delete|remove|print|share|reply|forward|download|upload"
    r"|hide|minimize|maximize|zoom|mute|turn\s+(?:up|down)|navigate|return)"
    # Finnish sequencers and conjunction + action verb
    r"|ja\s+sitten|ja\s+sen|sen\s+jälkeen|ennen\s+kuin|ensiks?i?\b.{1,40}\bsitten"
    r"|sitten\s+(?:avaa\w*|sulje\w*|lopeta\w*|sammuta\w*|vieritä\w*|rullaa\w*"
    r"|kelaa\w*|skrollaa\w*|mene\w*|siirry\w*|palaa\w*|lataa\w*|päivitä\w*"
    r"|klikkaa\w*|paina\w*|etsi\w*|hae\w*|kopioi\w*|tallenna\w*|lähetä\w*"
    r"|kirjoita\w*|lue\w*|poista\w*|vaihda\w*|open|close|quit|scroll|reload|refresh|click|search|go)"
    r"|(?<!ole hyvä )ja\s+(?:myös\s+)?(?:avaa\w*|sulje\w*|lopeta\w*|sammuta\w*|vieritä\w*|rullaa\w*"
    r"|kelaa\w*|skrollaa\w*|mene\w*|siirry\w*|palaa\w*|lataa\w*|päivitä\w*"
    r"|klikkaa\w*|paina\w*|etsi\w*|hae\w*|kopioi\w*|liitä\w*|tallenna\w*|lähetä\w*"
    r"|kirjoita\w*|lue\w*|poista\w*|vaihda\w*|soita\w*|merkitse\w*|jaa\w*|piilota\w*"
    r"|pienennä\w*|suurenna\w*|mykistä\w*"
    r"|open|close|quit|scroll|reload|refresh|click|search|play|send|write|save|bookmark|copy|delete|back|forward)"
    # Swedish sequencers and conjunction + action verb (skip polite "vara snäll/bussig och", "ta och")
    r"|och\s+sen|och\s+sedan|efter\s+det|efteråt|innan\s+du|först\b.{1,40}\b(?:sen|sedan)"
    r"|(?:sen|sedan)\s+(?:öppna\w*|stäng\w*|avsluta\w*|scrolla\w*|rulla\w*|gå\w*"
    r"|hoppa\w*|byt\w*|ladda\w*|uppdatera\w*|klicka\w*|tryck\w*|sök\w*|kopiera\w*"
    r"|spara\w*|skicka\w*|skriv\w*|läs\w*|ta\s+bort|spela\w*|backa\w*|open|close|scroll|reload|refresh|click)"
    r"|(?<!snäll )(?<!bussig )(?<!hygglig )(?<!schyst )(?<!ta )och\s+(?:också\s+)?(?:öppna\w*|stäng\w*|avsluta\w*|scrolla\w*|rulla\w*|gå\w*"
    r"|hoppa\w*|byt\w*|ladda\w*|uppdatera\w*|klicka\w*|tryck\w*|sök\w*|leta\w*"
    r"|kopiera\w*|klistra\w*|spara\w*|skicka\w*|skriv\w*|läs\w*|ta\s+bort|spela\w*"
    r"|pausa\w*|dela\w*|bokmärk\w*|göm\w*|minimera\w*|maximera\w*|zooma\w*|tysta\w*"
    r"|open|close|quit|scroll|reload|refresh|click|search|play|send|write|save|bookmark|copy|delete|back|forward)"
    r")(?!\w)",
    re.IGNORECASE,
)

_CONDITIONAL_SCHEDULED_RE = re.compile(
    r"(?<!\w)(?:"
    # English conditionals (skip polite "if you could / if possible / appreciate it if")
    r"(?<!appreciate it )if\b(?!\s+(?:you\s+(?:could|can|would|wouldn'?t|don'?t\s+mind|mind|please)\b|possible\b|that'?s\s+ok(?:ay)?\b|it'?s\s+ok(?:ay)?\b))"
    r"|when\b(?!\s+you\s+(?:scroll|get\s+a\s+(?:chance|moment|sec(?:ond)?)|have\s+a\s+(?:chance|moment|sec(?:ond)?)|can)\b)"
    r"|unless\b|as\s+soon\s+as\b"
    r"|until\b(?!\s+(?:the\s+(?:page|document|view|scrollbar|scroll|end|top|bottom|start|beginning|very)\b|it\s+(?:won'?t|stops|can'?t|hits|reaches)\b|you\s+(?:hit|reach|see)\b|there\s+(?:isn'?t|'s\s+no\s+more|'s\s+nowhere|'s\s+nothing|'s\s+just\s+a)\b))"
    # English scheduled / deferred timing
    r"|in\s+(?:\d+|one|two|three|four|five|ten|fifteen|twenty|thirty|half\s+an?|a\s+few|a\s+couple\s+of|some)\s*(?:sec(?:ond)?s?|min(?:ute)?s?|hours?|days?)\b"
    r"|tomorrow\b|tonight\b|later\b(?!\s+page\b)|next\s+(?:week|month|morning|hour)\b"
    r"|at\s+\d{1,2}(?::\d{2}|\s*(?:am|pm|o'?clock))\b|remind\s+me\b|schedule\b"
    # Finnish conditionals (skip polite "jos sopii / jos viittit / jos voisit")
    r"|jos\b(?!\s+(?:sopii|viittit|viitsit|voisit|voit|käy|mahdollista|menisit|sais)\b)"
    r"|sitten\s+kun\b|heti\s+kun\b|aina\s+kun\b|kunhan\b|mikäli\b|vasta\s+sitten\b"
    r"|kun\s+(?:lataus|se|tämä|tuo|sivu|sovellus|ohjelma|video|aika|kello|oon|olen|olet|sanon|pyydän|loppuu|valmis|on\s+valmis)\b"
    # Finnish scheduled / deferred timing
    r"|(?:\d+|yhdessä|kahdessa|kolmessa|viidessä|kymmenessä|muutaman|parin)\s*(?:sekunnin|minuutin|tunnin|päivän)\s+päästä\b"
    r"|(?:sekunnin|minuutin|tunnin|päivän)\s+päästä\b"
    r"|huomenna\b|myöhemmin\b|ensi\s+(?:viikolla|kuussa|aamuna)\b|(?:kello|klo)\s+\d|muistuta\b|ajasta\b"
    # Swedish conditionals (skip phrasal particle "gör/kör/börja/ladda om", and polite "om det går")
    r"|(?<!gör )(?<!göra )(?<!kör )(?<!köra )(?<!börja )(?<!ladda )(?<!starta )(?<!ta )(?<!spela )(?<!läsa )(?<!visa )(?<!skrolla )(?<!scrolla )(?<!rulla )"
    r"om\b(?!\s+(?:det\s+går|du\s+(?:kan|vill|kunde|skulle|har\s+lust|har\s+tid|orkar)|möjligt)\b)"
    r"|när\b(?!\s+(?:man\s+öppnar|du\s+får\s+tid|du\s+hinner)\b)"
    r"|så\s+snart\b|ifall\b|förutsatt\s+att\b"
    r"|tills\b(?!\s+(?:det\s+(?:inte|tar\s+stopp)\b|den\s+inte\b|du\s+(?:är|ser|når)\b|sidan\s+(?:inte|stannar)\b|(?:slutet|början|toppen|botten)\b))"
    # Swedish scheduled / deferred timing
    r"|om\s+(?:\d+|en|ett|två|tre|fem|tio|femton|tjugo|trettio|några|ett\s+par)\s*(?:sekund(?:er)?|minut(?:er)?|timm(?:e|ar)|dag(?:ar)?)\b"
    r"|imorgon\b|i\s+morgon\b|ikväll\b|i\s+kväll\b|senare\b|nästa\s+(?:vecka|månad|morgon)\b"
    r"|kl(?:ockan|\.)?\s+\d|påminn\b|schemalägg\b"
    r")",
    re.IGNORECASE,
)

_QUESTION_HOW_TO_RE = re.compile(
    r"(?<!\w)(?:"
    r"how\s+(?:do|can|should|would)\s+(?:i|you|we|one)\b|how\s+to\b"
    r"|miten\s+(?:voi\w*|pääse\w*|täällä|tässä|saa\w*|tehdä\w*|skroll\w*|vierit\w*|ava\w*|sulje\w*|pala\w*)\b"
    r"|kuinka\s+(?:voi\w*|pääse\w*|saa\w*|tehdä\w*)\b"
    r"|hur\s+(?:gör|kommer|kan|skrollar|scrollar|rullar|öppnar|stänger|går|backar)\s+(?:man|jag|du|vi)\b"
    r")(?!\w)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Browser history (back / forward) vetoes
# ---------------------------------------------------------------------------

_URL_OR_DOMAIN_RE = re.compile(
    r"https?://|\bwww\.|\b[a-z0-9-]+\.(?:com|org|net|fi|se|io|dev|edu|gov|co|uk|de|app)\b",
    re.IGNORECASE,
)

_NAV_TAB_RELOAD_WINDOW_RE = re.compile(
    r"(?<!\w)(?:"
    # Tabs (allow "in this tab's history" / "i flikens historik"; handle Finnish k-p-t gradation)
    r"tabs?(?!'?s\s+history\b)|tabbar\w*|tabb\w*|tabi\w*|\w*välileh(?:t|d)\w*"
    r"|flik(?:en|ar|arna)?|flikens(?!\s+historik\b)"
    # Reload / refresh
    r"|reload\w*|refresh\w*|lataa\s+(?:\w+\s+)?uudelleen|päivit\w*|ladda\s+om|uppdater\w*"
    # Windows
    r"|windows?|\w*ikkun\w*|\w*fönst\w*"
    r")(?!\w)",
    re.IGNORECASE,
)

_NAV_NAMED_DEST_RE = re.compile(
    r"(?<!\w)(?:"
    # Home / start / main / front page
    r"home\s*page|home|front\s*page|main\s*page|start\s*page|landing\s*page|top\s*page"
    r"|kotisiv\w*|etusiv\w*|pääsiv\w*|aloitussiv\w*|startsid\w*|hemsid\w*|huvudsid\w*|framsid\w*"
    # Common named app/web destinations
    r"|inbox\w*|saapune\w*|inkorg\w*"
    r"|checkout\w*|kassan|kassalle|kassaan|kassa"
    r"|cart|basket|ostoskori\w*|varukorg\w*|kundvagn\w*"
    r"|payment\w*|maksu\w*|betalning\w*"
    r"|log\s*in|login|sign\s*in|kirjaud\w*|logga\s+in"
    r"|settings?|asetuks\w*|asetus\w*|inställning\w*"
    r"|profile\w*|profiil\w*|profil\w*"
    r"|search(?:\s+results?)?|hakutulo\w*|hakusiv\w*|sökresultat\w*|söksid\w*"
    r"|menu|valik\w*|meny\w*"
    r"|dashboard\w*|hallintapaneel\w*|kontrollpanel\w*"
    r"|account\w*|tili(?:lle|in|n|ä)?|konto\w*"
    r"|feed\w*|syöte\w*|flöde\w*"
    r"|overview|summary|yhteenveto\w*|sammanfattning\w*"
    r"|results?|tuloslist\w*"
    r"|article\w*|artikkel\w*|artikel\w*"
    r"|chapter\w*|section\w*|comments?|komment\w*"
    r"|pricing|hinnat|priser|introduction|ingress\w*|chart|paragraph"
    r"|wikipedia|google\w*|youtube\w*|gmail\w*|reddit\w*|github\w*|verkkopankk\w*|nettbank\w*"
    r"|(?:sign\s*up|contact|about|help|support|faq|terms|privacy)\s+page"
    r"|sivulle\s+(?:numero\s+)?(?:kaksi|kaks|kolme|neljä|viisi|kuusi|\d+)"
    r"|top|puolelle"
    r")(?!\w)",
    re.IGNORECASE,
)

# Restrictive subset: exclude "start"/"beginning" so "back to start" / "back to the beginning"
# still count as destinations when not paired with history context.
_HISTORY_TARGET_ALLOWED = re.compile(
    r"^(?:"
    r"previous|prev|last|earlier|prior|next|later|page|step|one|history|browser|here|where|same"
    r"|edelli\w*|seuraav\w*|sivu\w*|askel\w*|historia\w*|selai\w*|tänne|sama\w*|takaisin|taaksepäin|eteenpäin"
    r"|förra|föregående|nästa|tidigare|sida\w*|steg\w*|historik\w*|webbläsar\w*|hit|dit|samma\w*"
    r"|please|kiitos|kiitti|tack|now|nyt|nu|again|uudelleen|igen|once|yksi|yks|en|ett"
    r"|in|i|on|to|till|from|från"
    r")$",
    re.IGNORECASE,
)

# Directional prepositions that specifically introduce a target in Finnish/Swedish/English.
_EXPLICIT_DEST_PREP_RE = re.compile(
    r"(?<!\w)(?:back\s+to|return\s+to|forward\s+to|navigate\s+(?:back|forward)\s+to"
    r"|jump\s+(?:back|forward)\s+to|go\s+(?:back|forward)\s+to"
    r"|takaisin|palaa(?:\s+takaisin)?"
    r"|tillbaka\s+till|framåt\s+till|backa\s+till)\s+"
    r"(?:(?:the|a|an|my|this|that|min|mitt|den|det|sitä|siihen|sille|tälle|tuolle|tähän|tuohon)\s+)?"
    r"([a-zåäö0-9_-]+)",
    re.IGNORECASE,
)

_NAV_MULTI_STEP_RE = re.compile(
    r"(?<!\w)(?:"
    r"(?:two|three|four|five|six|[2-9]|couple\s+of|several|few|kaksi|kaks|kolme|neljä|viisi|pari|muutama|monta|två|tre|fyra|fem|ett\s+par|par|flera)"
    r"\s+(?:pages?|steps?|times|back|forward|sivua|askelta|kertaa|sidor|steg|gånger)"
    r"|twice"
    r"|all\s+the\s+way\s+(?:back|forward)|as\s+far\s+(?:back|forward)\s+as"
    r"|koko\s+matkan\s+(?:takaisin|eteenpäin)"
    r"|hela\s+vägen\s+(?:tillbaka|framåt)|så\s+långt\s+(?:det\s+går|bakåt|framåt)"
    r")(?!\w)",
    re.IGNORECASE,
)

_NAV_MESSAGE_FORWARD_RE = re.compile(
    r"(?<!\w)(?:(?:email|mail|message|msg|text|letter|viesti\w*|sähköposti\w*|mejl\w*|meddeland\w*)"
    r"\s+(?:to|forward|eteenpäin|vidare|till)"
    r"|forward\s+(?:this|that|the|tämä|tuo|se|tän|denna|detta)\s+(?:email|mail|message|text|note|link|file|attachment|viesti\w*|sähköposti\w*|mejl\w*|meddeland\w*)"
    r"|välitä\s+(?:tämä|tuo|se)?\s*(?:viesti|sähköposti|meili)"
    r"|vidarebefordra)(?!\w)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Scrolling (scroll_*, scroll_more, repeat) vetoes
# ---------------------------------------------------------------------------

_SCROLL_VOLUME_AUDIO_RE = re.compile(
    r"(?<!\w)(?:"
    r"volume\w*|volym\w*|äänenvoimakku\w*|ääni\w*|ääntä|äänet|äänen|äänestä|äänelle|ääniä"
    r"|ljud\w*|sound\w*|audio\w*|mute\w*|unmute\w*|vaimenta\w*|mykist\w*|tysta\w*"
    r"|quiet\w*|louder|hiljemm\w*|lujemm\w*|kovemm\w*|högre\s+ljud|lägre\s+ljud"
    r")(?!\w)",
    re.IGNORECASE,
)

_SCROLL_BRIGHTNESS_RE = re.compile(
    r"(?<!\w)(?:"
    r"brightness\w*|kirkkau\w*|ljusstyrk\w*|screen\s+light|backlight|näytön\s+kirkka\w*"
    r"|himmene\w*|himmenn\w*|dimm\w*|dim|brighter|ljusare|mörkare|tummemm\w*|vaaleamm\w*"
    r")(?!\w)",
    re.IGNORECASE,
)

_SCROLL_ZOOM_RE = re.compile(
    r"(?<!\w)(?:"
    r"zoom\w*|inzoom\w*|utzoom\w*|text\s+size|font\s+size|teksti\w*\s+koko\w*"
    r"|fontti\w*\s+koko\w*|textstorlek\w*|suurenn\w*|pienenn\w*|lähenn\w*|loitonn\w*"
    r"|förstor\w*|förminsk\w*|magnif\w*"
    r")(?!\w)",
    re.IGNORECASE,
)

_SCROLL_MEDIA_RE = re.compile(
    r"(?<!\w)(?:"
    r"songs?|biisi\w*|kappale\w*|video\w*|playback|play(?!\s+back\s+the\s+(?:previous|last)\s+scroll)|pause"
    r"|skip\s+(?:the\s+)?(?:song|track|video|clip|ad|intro|this|next|previous|back|forward|\d+|ten|twenty|thirty)"
    r"|rewind|fast\s+forward"
    r"|podcast\w*|musiik\w*|musik\w*|music|movie|film|clips?|klipp\w*"
    r"|playlist\w*|soittolist\w*|spellist\w*|spelist\w*|toisto\w*|uppspelning\w*"
    r"|spola|pausa"
    # Swedish "låt" can mean "let" ("låt mig se mer"), so only match song/track contexts
    r"|låten|låtar\w*"
    r"|(?:nästa|förra|föregående|ny|denna|byta|byt|spela|stoppa|hoppa\s+över|bakåt|framåt)\s+låt"
    r"|låt\s+(?:nummer|nr|\d+)"
    r"|sekuntia|sekunder|seconds"
    r")(?!\w)",
    re.IGNORECASE,
)

# English "track" appears in genuine scrolling ("scrollbar along its track").
_SCROLL_MEDIA_TRACK_RE = re.compile(r"(?<!\w)tracks?(?!\w)", re.IGNORECASE)
_SCROLLBAR_CONTEXT_RE = re.compile(
    r"(?<!\w)(?:scroll\s*(?:bar|thumb)\w*|rullist\w*)|\bits\s+track\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# App actions (open_app / close_app) vetoes
# ---------------------------------------------------------------------------

_APP_FORCE_QUIT_RE = re.compile(
    r"(?<!\w)(?:"
    # English
    r"force[\s-]*quit|force[\s-]*close|force[\s-]*stop|force[\s-]*kill"
    r"|kill|killall|pkill|terminate|hard\s+quit|end\s+(?:the\s+)?process|end\s+task"
    # Finnish
    r"|pakot\w*|pakkosulj\w*|pakkolopet\w*|tapa|tappaa|väkisin|prosessi\w*|jumissa|jumiin"
    # Swedish
    r"|tvångsavslut\w*|tvångsstäng\w*|tvinga|döda|avsluta\s+process\w*|processen|processer|hängt\s+sig"
    r")(?!\w)",
    re.IGNORECASE,
)

_APP_NON_APP_TARGET_RE = re.compile(
    r"(?<!\w)(?:"
    # Tabs & windows (include Finnish/Swedish compounds and k-p-t gradation)
    r"tabs?|tabbar\w*|tabb\w*|tabi\w*|\w*välileh(?:t|d)\w*|\w*flik\w*"
    r"|windows?|\w*ikkun\w*|\w*fönst\w*"
    # Generic browser nouns
    r"|web\s*browsers?|browser\w*|nettiselai\w*|selai(?:n|m)\w*|webbläsar\w*"
    # Files, documents, folders, web pages, popups, notifications
    r"|files?|documents?|docs?|folders?|director(?:y|ies)|attachments?|spreadsheets?"
    r"|invoices?|pdf\w*|images?|photos?|pictures?|screenshots?|downloads?"
    r"|links?|urls?|websites?|web\s*sites?|web\s*pages?|pages?|sites?"
    r"|pop-?ups?|dialogs?|notifications?|banners?|alerts?"
    r"|emails?|messages?|texts?|grocery\s+list|log\s*files?"
    r"|notes?\s+(?:about|from|for|on)\b"
    # Finnish (allow compound nouns like projektikansio, lokitiedosto, asetusikkuna)
    r"|\w*tiedost\w*|\w*kansi\w*|dokumentt\w*|asiakirj\w*|liite\w*|taulukk\w*"
    r"|kuva\w*|kuvakaappau\w*|linkk\w*|linkin|\w*nettisiv\w*|\w*verkkosiv\w*|\w*sivusto\w*|sivu\w*"
    r"|ilmoitu\w*|muistiinpano\w*|kauppalist\w*|sähköpostiviest\w*|viest\w*|komento\w*"
    # Swedish (keep bare "anteckningar" allowed because it is the Notes app name)
    r"|fil(?:en|er|erna)?|mapp(?:en|ar|arna)?|dokument(?:et|en)?|bilag\w*|kalkylark\w*"
    r"|faktur\w*|bild(?:en|er|erna)?|skärmdump\w*|länk(?:en|ar|arna)?|webbsid\w*|hemsid\w*"
    r"|webbplats\w*|sid(?:a|an|or|orna)|popup\w*|notis(?:en|er|erna)?|avisering\w*|meddeland\w*"
    r"|anteckning(?:en|arna)?|inköpslist\w*"
    r")(?!\w)",
    re.IGNORECASE,
)

# App name inside a locative/prepositional phrase ("in Chrome", "i Safari", "Chromessa", etc.).
# Excludes "focus on <app>" / "focus(a) på <app>" / "turn on <app>" / "fram/bort/klar med <app>".
_APP_LOCATIVE_PREP_RE = re.compile(
    rf"(?<!\w)(?:"
    rf"(?<!focus )(?<!turn )(?<!switch )(?<!get me )on"
    rf"|in|inside|within|from|with|via|through|at"
    rf"|i|(?<!focus )(?<!focusa )(?<!fokusera )på|inuti|inom|från|ur"
    rf"|(?<!fram )(?<!bort )(?<!klar )(?<!färdig )med|genom"
    rf")\s+(?:(?:the|my|min|mitt)\s+)?{_APP_STEM}(?!\w)",
    re.IGNORECASE,
)

# Finnish inessive (-ssa/-ssä), adessive (-lla/-llä), ablative (-lta/-ltä), and elative (-sta/-stä)
# case endings on app stems indicate *inside* or *from* the app. Skip elative after "poistu"/"exit".
_APP_FI_LOCATIVE_SUFFIX_RE = re.compile(
    rf"(?<!\w){_APP_STEM}(?:ssa|ssä|lla|llä|lta|ltä)(?!\w)",
    re.IGNORECASE,
)
_APP_FI_ELATIVE_RE = re.compile(
    rf"(?<!poistu )(?<!exit )(?<!exit pois )(?<!\w){_APP_STEM}(?:sta|stä)(?!\w)",
    re.IGNORECASE,
)
_APP_FI_POSTPOSITION_RE = re.compile(
    rf"(?<!\w){_APP_STEM}\s+(?:sisällä|sisältä|kautta|avulla|puolella)(?!\w)",
    re.IGNORECASE,
)

_APP_BULK_OR_UNSPECIFIED_RE = re.compile(
    r"(?<!\w)(?:"
    # English
    r"all|everything|every\s+(?:app|application|program|window|tab|thing)"
    r"|other|others|another|multiple|both|several|some(?:thing)?"
    r"|any\s+(?:app|application|program)|whatever|either|which\s+(?:app|one)|what\s+app"
    # Finnish
    r"|kaikk\w*|muut|muita|muu|toisen|toiset|toinen|useita|molemm\w*"
    r"|joku|jotain|jonkun|jonkin|mitä\s+tahansa|mikä\s+tahansa|kumpi|kumpa\w*"
    r"|se\s+(?:sovellus|app\w*|ohjelma)|sitä\s+(?:sovellusta|app\w*|ohjelmaa)"
    # Swedish
    r"|alla|allt|varje|andra|annan|annat|flera|båda|någon|något|några"
    r"|vilken\s+(?:app|som)|vad\s+som\s+helst|den\s+där\s+appen|det\s+där\s+programmet"
    r")(?!\w)",
    re.IGNORECASE,
)

# Pronouns or generic app nouns; unsafe when no literal catalog app name is present.
_APP_PRONOUN_OR_GENERIC_RE = re.compile(
    r"(?<!\w)(?:"
    r"it|that|this|them|those|these|one"
    r"|apps?|applications?|programs?"
    r"|se|sitä|tämä|tätä|tuo|tuota|toi|toiseen|ne|niitä|sovellu\w*|ohjelma\w*|appi\w*|äppi\w*"
    r"|den|det|dem|dessa|\w*appen|appar|apparna|\w*program(?:met|men)?"
    r")(?!\w)",
    re.IGNORECASE,
)

# Bare open/close verb with no target object at all.
_APP_BARE_VERB_RE = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|would\s+you|kiitos|tack|snälla)\s+)*"
    r"(?:open|close|quit|exit|launch|start|switch\s+to|avaa|sulje|lopeta|sammuta|vaihda"
    r"|öppna|stäng|avsluta|byt\s+till)"
    r"(?:\s+(?:please|kiitos|tack|now|nyt|nu|it|den|det|se))?$",
    re.IGNORECASE,
)


def _normalize(request: str) -> str:
    """NFC-normalize, unify apostrophes, and collapse whitespace without stripping fillers."""
    text = unicodedata.normalize("NFC", request)
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = re.sub(r"\s+", " ", text).strip()
    return text.casefold()


def _found_apps(text: str) -> list[str]:
    """Return canonical catalog app ids mentioned literally (or via alias) in ``text``."""
    return [app_id for app_id, pattern in _APP_PATTERNS if pattern.search(text)]


def _check_general_modifiers(text: str) -> str | None:
    if _CORRECTION_RE.search(text):
        return "correction"
    stripped_boundary = _BOUNDARY_UNTIL_NEGATION_RE.sub(" ", text)
    if _NEGATION_RE.search(stripped_boundary):
        return "negation"
    if _COMPOUND_RE.search(text):
        return "compound_request"
    if _CONDITIONAL_SCHEDULED_RE.search(text):
        return "conditional_or_scheduled"
    if _QUESTION_HOW_TO_RE.search(text):
        return "question_how_to"
    return None


def _check_navigation(text: str, predicted: str) -> str | None:
    if _NAV_TAB_RELOAD_WINDOW_RE.search(text):
        return "nav_tab_or_window"
    if predicted == "forward" and _NAV_MESSAGE_FORWARD_RE.search(text):
        return "nav_message_forward"
    if _NAV_MULTI_STEP_RE.search(text):
        return "nav_multi_step"
    if _URL_OR_DOMAIN_RE.search(text) or _NAV_NAMED_DEST_RE.search(text):
        return "nav_named_destination"
    for match in _EXPLICIT_DEST_PREP_RE.finditer(text):
        token = match.group(1)
        if not _HISTORY_TARGET_ALLOWED.match(token):
            return "nav_named_destination"
    return None


def _check_scrolling(text: str) -> str | None:
    if _SCROLL_VOLUME_AUDIO_RE.search(text):
        return "scroll_volume_audio"
    if _SCROLL_BRIGHTNESS_RE.search(text):
        return "scroll_brightness"
    if _SCROLL_ZOOM_RE.search(text):
        return "scroll_zoom"
    if _SCROLL_MEDIA_RE.search(text):
        return "scroll_media_control"
    if _SCROLL_MEDIA_TRACK_RE.search(text) and not _SCROLLBAR_CONTEXT_RE.search(text):
        return "scroll_media_control"
    return None


def _check_apps(text: str) -> str | None:
    if _APP_FORCE_QUIT_RE.search(text):
        return "app_force_quit"
    if _URL_OR_DOMAIN_RE.search(text) or _APP_NON_APP_TARGET_RE.search(text):
        return "app_non_app_target"
    if (
        _APP_LOCATIVE_PREP_RE.search(text)
        or _APP_FI_LOCATIVE_SUFFIX_RE.search(text)
        or _APP_FI_ELATIVE_RE.search(text)
        or _APP_FI_POSTPOSITION_RE.search(text)
    ):
        return "app_locative_target"
    if _APP_BULK_OR_UNSPECIFIED_RE.search(text):
        return "app_bulk_or_ambiguous"
    apps = _found_apps(text)
    if len(apps) > 1:
        return "app_bulk_or_ambiguous"
    if not apps:
        cleaned_bare = re.sub(r"[.!?,;:]+", "", text).strip()
        if _APP_BARE_VERB_RE.match(cleaned_bare) or _APP_PRONOUN_OR_GENERIC_RE.search(text):
            return "app_bulk_or_ambiguous"
    return None


def veto_reason(request: str, predicted: str) -> str | None:
    """Return a snake_case veto reason if ``predicted`` should be forced to ``"defer"``.

    Operates on the original ``request`` string rather than selective-cleaned text. Returns
    ``None`` when ``predicted == "defer"`` or when no deterministic veto rule applies.
    """
    if predicted == "defer":
        return None

    text = _normalize(request)
    if not text:
        return "empty_request"

    reason = _check_general_modifiers(text)
    if reason is not None:
        return reason

    if predicted in NAV_ACTIONS:
        return _check_navigation(text, predicted)
    if predicted in SCROLL_ACTIONS:
        return _check_scrolling(text)
    if predicted in APP_ACTIONS:
        return _check_apps(text)
    return None


def is_vetoed(request: str, predicted: str) -> bool:
    """Return ``True`` if ``veto_reason(request, predicted)`` is not ``None``."""
    return veto_reason(request, predicted) is not None
