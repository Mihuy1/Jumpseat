"""Check one or all authored files on their own. Reads no other dataset."""

import json
import re
import sys
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
LANGUAGES = ("en", "fi", "sv", "fi-en", "sv-en")
LABELS = (
    "scroll_up",
    "scroll_down",
    "scroll_top",
    "scroll_middle",
    "scroll_bottom",
    "scroll_more",
    "repeat",
    "open_app",
    "close_app",
    "back",
    "forward",
    "defer",
)
FIELDS = {"text", "language", "label", "family", "category"}
SIMILAR = 0.9


def key(s):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFC", s).casefold()))


def similar(a, b):
    match = SequenceMatcher(None, a, b, autojunk=False)
    return (
        match.real_quick_ratio() >= SIMILAR
        and match.quick_ratio() >= SIMILAR
        and match.ratio() >= SIMILAR
    )


def check(lang):
    errors, rows, seen, families = [], [], {}, {}
    for number, line in enumerate((DATA / f"{lang}.jsonl").read_text().splitlines(), 1):
        row = json.loads(line)
        if set(row) != FIELDS or row["language"] != lang or row["label"] not in LABELS:
            errors.append(f"{number}: wrong fields, language or label")
            continue
        k = key(row["text"])
        if not k or k in seen:
            errors.append(f"{number}: empty or repeats line {seen.get(k)}: {row['text']}")
        if not row["family"].startswith(f"{lang}-x-") or not row["category"]:
            errors.append(f"{number}: wrong family or category")
        if families.setdefault(row["family"], row["label"]) != row["label"]:
            errors.append(f"{number}: family has more than one label: {row['family']}")
        for other, (previous, label) in enumerate(rows, 1):
            # A near miss with another label is useful, a near copy with the same one is not.
            if label == row["label"] and len(k) > 12 and similar(k, previous):
                errors.append(f"{number}: nearly the same as {previous!r}: {row['text']}")
                break
        seen[k] = number
        rows.append((k, row["label"]))
    sizes = Counter(
        json.loads(s)["family"] for s in (DATA / f"{lang}.jsonl").read_text().splitlines()
    )
    errors += [f"family larger than 4: {f}" for f, n in sizes.items() if n > 4]
    short = sum(len(k.split()) <= 5 for k, _ in rows) / max(1, len(rows))
    starts = Counter((label, " ".join(k.split()[:2])) for k, label in rows).most_common(5)
    print(f"{lang}: {len(rows)} rows, {len(sizes)} families, {short:.0%} of 5 words or fewer")
    print("  labels:", dict(Counter(label for _, label in rows)))
    print("  most common first two words:", starts)
    for error in errors:
        print("  ERROR", error)
    return not errors


if __name__ == "__main__":
    results = [check(lang) for lang in sys.argv[1:] or LANGUAGES]
    sys.exit(not all(results))
