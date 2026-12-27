"""ISO language codes and defaults from macOS preferences and input sources."""
from __future__ import annotations

import ctypes
import re
import sys
import threading
from collections.abc import Iterable
from functools import lru_cache

# macOS and the Speech models name these languages differently.
_SAME = {"nb": "no", "tl": "fil"}


@lru_cache(maxsize=256)
def language_code(code: str) -> str | None:
    """The shortest ISO 639 code for a language, as the catalog spells it, if the code is valid."""
    if not re.fullmatch(r"[a-z]{2,3}", code):
        return None
    from iso639 import Lang
    from iso639.exceptions import InvalidLanguageValue

    try:
        language = Lang(code)
    except InvalidLanguageValue:
        return None
    if code not in (language.pt1, language.pt2b, language.pt2t, language.pt3, language.pt5):
        return None
    short = language.pt1 or language.pt3 or language.pt2t or language.pt5
    return _SAME.get(short, short)


def normalize_languages(locales: Iterable[str]) -> tuple[str, ...]:
    """Normalize macOS locale tags to distinct base languages, in preference order."""
    codes = (re.split("[-_]", locale.lower(), maxsplit=1)[0] for locale in locales)
    return tuple(dict.fromkeys(code for raw in codes if (code := language_code(raw))))


def infer_languages() -> tuple[str, ...]:
    """Read preferred languages and enabled keyboard input sources on the Mac."""
    if sys.platform != "darwin":
        return ()
    from Foundation import NSLocale

    preferred = tuple(NSLocale.preferredLanguages())
    # Text Input Services only exposes the user's sources from the main thread.
    keyboards = _keyboard_languages() if threading.current_thread() is threading.main_thread() else ()
    return normalize_languages((*preferred, *keyboards))


def _keyboard_languages() -> tuple[str, ...]:
    import objc
    from Foundation import NSDictionary

    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, index = ctypes.c_void_p, ctypes.c_long
    carbon.TISCreateInputSourceList.argtypes = [ptr, ctypes.c_bool]
    carbon.TISCreateInputSourceList.restype = ptr
    carbon.TISGetInputSourceProperty.argtypes = [ptr, ptr]
    carbon.TISGetInputSourceProperty.restype = ptr
    core.CFArrayGetCount.argtypes, core.CFArrayGetCount.restype = [ptr], index
    core.CFArrayGetValueAtIndex.argtypes, core.CFArrayGetValueAtIndex.restype = [ptr, index], ptr
    core.CFRelease.argtypes, core.CFRelease.restype = [ptr], None

    def constant(name: str):
        return objc.objc_object(c_void_p=ptr.in_dll(carbon, name).value)

    filters = NSDictionary.dictionaryWithObject_forKey_(
        constant("kTISCategoryKeyboardInputSource"), constant("kTISPropertyInputSourceCategory"),
    )
    sources = carbon.TISCreateInputSourceList(objc.pyobjc_id(filters), False)
    if not sources:
        return ()
    try:
        key = ptr.in_dll(carbon, "kTISPropertyInputSourceLanguages")
        found = []
        for i in range(core.CFArrayGetCount(sources)):
            source = core.CFArrayGetValueAtIndex(sources, i)
            value = carbon.TISGetInputSourceProperty(source, key)
            if value and core.CFArrayGetCount(value):
                # The first language is the one the input source is primarily intended for.
                primary = core.CFArrayGetValueAtIndex(value, 0)
                found.append(str(objc.objc_object(c_void_p=primary)))
        return tuple(found)
    finally:
        core.CFRelease(sources)
