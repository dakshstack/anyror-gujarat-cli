"""Gujarati text helpers: digits, transliteration, fuzzy name and number matching.

AnyRoR shows almost everything in Gujarati script. Agents (and their users)
usually type English names and ASCII numbers, so every lookup goes through
these helpers:

* ``to_ascii_digits`` / ``to_gujarati_digits`` convert ૦-૯ <-> 0-9.
* ``transliterate`` gives a rough Latin rendering of Gujarati text, good
  enough to compare against an English spelling ("ભાવનગર" -> "bhavanagar").
* ``name_key`` reduces either script to a consonant skeleton so spelling
  variants ("Lakhpat", "Lkhpt", "લખપત") compare equal.
* ``survey_key`` normalises survey / khata / entry numbers, including paiki
  forms ("221/p1", "221 પૈકી ૧", "221p૧").
"""

from __future__ import annotations

import difflib
import re
import unicodedata

_GU_DIGITS = "૦૧૨૩૪૫૬૭૮૯"
_TO_ASCII = str.maketrans(_GU_DIGITS, "0123456789")
_TO_GU = str.maketrans("0123456789", _GU_DIGITS)


def to_ascii_digits(s: str) -> str:
    return str(s).translate(_TO_ASCII)


def to_gujarati_digits(s: str) -> str:
    return str(s).translate(_TO_GU)


def has_gujarati(s: str) -> bool:
    return any("઀" <= ch <= "૿" for ch in str(s))


# --------------------------------------------------------------------------
# Transliteration (Gujarati -> Latin, simplified ISO-15919-ish, lowercase)
# --------------------------------------------------------------------------

_CONSONANTS = {
    "ક": "k", "ખ": "kh", "ગ": "g", "ઘ": "gh", "ઙ": "n",
    "ચ": "ch", "છ": "chh", "જ": "j", "ઝ": "jh", "ઞ": "n",
    "ટ": "t", "ઠ": "th", "ડ": "d", "ઢ": "dh", "ણ": "n",
    "ત": "t", "થ": "th", "દ": "d", "ધ": "dh", "ન": "n",
    "પ": "p", "ફ": "f", "બ": "b", "ભ": "bh", "મ": "m",
    "ય": "y", "ર": "r", "લ": "l", "ળ": "l", "વ": "v",
    "શ": "sh", "ષ": "sh", "સ": "s", "હ": "h",
}
_VOWELS = {
    "અ": "a", "આ": "a", "ઇ": "i", "ઈ": "i", "ઉ": "u", "ઊ": "u",
    "ઋ": "ru", "એ": "e", "ઐ": "ai", "ઓ": "o", "ઔ": "au", "ઍ": "e", "ઑ": "o",
}
_MATRAS = {
    "ા": "a", "િ": "i", "ી": "i", "ુ": "u", "ૂ": "u", "ૃ": "ru",
    "ે": "e", "ૈ": "ai", "ો": "o", "ૌ": "au", "ૅ": "e", "ૉ": "o",
}
_VIRAMA = "્"
_ANUSVARA = {"ં": "n", "ઁ": "n", "ઃ": "h"}
_NUKTA = "઼"


def transliterate(s: str) -> str:
    """Rough Gujarati -> Latin. Non-Gujarati characters pass through."""
    s = unicodedata.normalize("NFC", str(s))
    out: list[str] = []
    chars = [c for c in s if c != _NUKTA]
    n = len(chars)
    for i, ch in enumerate(chars):
        if ch in _CONSONANTS:
            out.append(_CONSONANTS[ch])
            nxt = chars[i + 1] if i + 1 < n else ""
            if nxt in _MATRAS or nxt == _VIRAMA:
                continue
            # Inherent 'a' (schwa); dropped at word end, as Gujarati speakers do.
            if nxt and ("઀" <= nxt <= "૿") and nxt not in _ANUSVARA:
                out.append("a")
            elif nxt in _ANUSVARA:
                out.append("a")
        elif ch in _MATRAS:
            out.append(_MATRAS[ch])
        elif ch in _VOWELS:
            out.append(_VOWELS[ch])
        elif ch in _ANUSVARA:
            out.append(_ANUSVARA[ch])
        elif ch == _VIRAMA:
            continue
        else:
            out.append(to_ascii_digits(ch))
    return "".join(out).lower()


def _ascii_fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


# English words used in taluka/village names -> how the Gujarati name reads.
_GLOSSARY = {
    "city": "shaher", "shahar": "shaher", "west": "pashchim", "east": "purv",
    "north": "uttar", "south": "dakshin", "rural": "gramya", "gramin": "gramya",
    "new": "nava", "old": "juna", "big": "mota", "small": "nana",
}


def name_key(s: str) -> str:
    """Consonant skeleton used for script- and spelling-insensitive matching."""
    s = str(s)
    # Drop trailing village codes such as "અકરી - 040" and parenthesised parts.
    s = re.sub(r"\s*[-–]\s*[0-9૦-૯]+\s*$", "", s)
    # Keep bracketed parts: "વડોદરા શહેર (પશ્ચિમ)" and "(પૂર્વ)" are different talukas.
    if has_gujarati(s):
        latin = transliterate(s)
    else:
        latin = " ".join(_GLOSSARY.get(w, w) for w in re.findall(r"[a-z]+", _ascii_fold(s)))
    latin = re.sub(r"[^a-z]", "", latin)
    # Phonetic folding of common English spelling variants.
    for a, b in (("chh", "c"), ("ch", "c"), ("sh", "s"), ("kh", "k"),
                 ("gh", "g"), ("jh", "j"), ("th", "t"), ("dh", "d"),
                 ("ph", "f"), ("bh", "b"), ("w", "v"), ("z", "j"),
                 ("q", "k"), ("x", "ks"), ("ee", "i"), ("oo", "u")):
        latin = latin.replace(a, b)
    skeleton = re.sub(r"[aeiouy]", "", latin)
    skeleton = re.sub(r"(.)\1+", r"\1", skeleton)
    return skeleton or latin


def name_score(query: str, candidate: str) -> float:
    """0..1 similarity between a user-typed name and an option text."""
    q, c = str(query).strip(), str(candidate).strip()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    c_main = re.sub(r"\s*[-–]\s*[0-9૦-૯]+\s*$", "", c).strip()
    if q.lower() == c_main.lower():
        return 1.0
    qk, ck = name_key(q), name_key(c)
    if not qk or not ck:
        return 0.0
    if qk == ck:
        return 0.95
    ratio = 0.9 * difflib.SequenceMatcher(None, qk, ck).ratio()
    # "Vadodara" vs "વડોદરા શહેર (પશ્ચિમ)": a whole-name prefix is a strong hint
    # (several such hits surface as an 'ambiguous' error listing all of them).
    if len(qk) >= 3 and ck.startswith(qk):
        ratio = max(ratio, 0.85)
    # "Vadodara West" vs "વડોદરા શહેર (પશ્ચિમ)": every typed word is in the name.
    qw = [name_key(w) for w in re.split(r"[\s()\-]+", q) if w]
    cw = {name_key(w) for w in re.split(r"[\s()\-]+", c_main) if w}
    if len(qw) > 1 and all(w in cw for w in qw):
        ratio = max(ratio, 0.88)
    return ratio


# --------------------------------------------------------------------------
# Survey / khata / entry numbers
# --------------------------------------------------------------------------

_PAIKI = re.compile(r"\s*(?:પૈકી|પેકી|paiki|pk|પ)\s*", re.I)


def survey_key(s: str) -> str:
    """Normalise a survey/khata/entry number for comparison.

    "221/p1", "221 p 1", "221પૈકી૧", "221/પ૧" -> "221p1";
    "48/1" stays distinguishable from "481" ("48/1" -> "48/1").
    """
    s = to_ascii_digits(str(s)).replace("~~", " ").strip().lower()
    s = _PAIKI.sub("p", s)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"/+p", "p", s)      # "/p" and "p" are used interchangeably
    s = re.sub(r"[\\|]+", "/", s)
    return s.strip("/")


def survey_loose_key(s: str) -> str:
    """Even looser: slashes removed too (last-resort match)."""
    return survey_key(s).replace("/", "")
