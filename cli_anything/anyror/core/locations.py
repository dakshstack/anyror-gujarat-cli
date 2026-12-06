"""Districts (static) and fuzzy resolution of districts, talukas and villages.

District codes and Gujarati names are the ``ddlDistrict`` options of the live
portal (34 districts, October 2026). Talukas and villages are fetched live and
cached on disk, because there are ~250 talukas and ~18,000 villages and they
change (new talukas and districts are created from time to time).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .errors import Ambiguous, NotFound
from .text import name_score, to_ascii_digits


@dataclass(frozen=True)
class District:
    code: str
    name_gu: str
    name_en: str
    aliases: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {"code": self.code, "name_en": self.name_en, "name_gu": self.name_gu}


DISTRICTS: tuple[District, ...] = (
    District("01", "કચ્છ", "Kutch", ("Kachchh", "Bhuj")),
    District("02", "બનાસકાંઠા", "Banaskantha", ("Palanpur",)),
    District("03", "પાટણ", "Patan"),
    District("04", "મહેસાણા", "Mehsana", ("Mahesana",)),
    District("05", "સાબરકાંઠા", "Sabarkantha", ("Himmatnagar",)),
    District("06", "ગાંધીનગર", "Gandhinagar"),
    District("07", "અમદાવાદ", "Ahmedabad", ("Amdavad",)),
    District("08", "સુરેન્દ્રનગર", "Surendranagar"),
    District("09", "રાજકોટ", "Rajkot"),
    District("10", "જામનગર", "Jamnagar"),
    District("11", "પોરબંદર", "Porbandar"),
    District("12", "જુનાગઢ", "Junagadh"),
    District("13", "અમરેલી", "Amreli"),
    District("14", "ભાવનગર", "Bhavnagar"),
    District("15", "આણંદ", "Anand"),
    District("16", "ખેડા", "Kheda", ("Nadiad",)),
    District("17", "પંચમહાલ", "Panchmahal", ("Panch Mahals", "Godhra")),
    District("18", "દાહોદ", "Dahod"),
    District("19", "વડોદરા", "Vadodara", ("Baroda",)),
    District("20", "નર્મદા", "Narmada", ("Rajpipla",)),
    District("21", "ભરુચ", "Bharuch", ("Broach",)),
    District("22", "સુરત", "Surat"),
    District("23", "ડાંગ", "Dang", ("Dangs", "Ahwa")),
    District("24", "નવસારી", "Navsari"),
    District("25", "વલસાડ", "Valsad"),
    District("26", "તાપી", "Tapi", ("Vyara",)),
    District("27", "દેવભુમિ દ્વારકા", "Devbhumi Dwarka", ("Dwarka",)),
    District("28", "મોરબી", "Morbi"),
    District("29", "ગીર સોમનાથ", "Gir Somnath", ("Veraval",)),
    District("30", "બોટાદ", "Botad"),
    District("31", "અરવલ્લી", "Aravalli", ("Modasa",)),
    District("32", "મહિસાગર", "Mahisagar", ("Lunawada",)),
    District("33", "છોટાઉદેપુર", "Chhota Udepur", ("Chhota Udaipur",)),
    District("34", "વાવ-થરાદ", "Vav-Tharad", ("Tharad", "Vav")),
)


def resolve_district(query: str, live_options: Iterable[tuple[str, str]] | None = None
                     ) -> tuple[str, str]:
    """Return (code, gujarati_name) for a code, English or Gujarati name.

    ``live_options`` (value, text) from the page take precedence so a newly
    created district still resolves by its Gujarati name or code.
    """
    q = to_ascii_digits(str(query).strip())
    if not q:
        raise NotFound("No district given.", hint="Run 'anyror districts'.")
    live = [(v, t) for v, t in (live_options or []) if v not in ("", "0", "-1")]
    if q.isdigit():
        code = q.zfill(2)
        for v, t in live:
            if v == code:
                return v, t
        for d in DISTRICTS:
            if d.code == code:
                return d.code, d.name_gu
        raise NotFound(f"No district with code {code}.", hint="Run 'anyror districts'.")
    candidates: list[tuple[float, str, str]] = []
    for d in DISTRICTS:
        score = max(name_score(q, n) for n in (d.name_en, d.name_gu, *d.aliases))
        candidates.append((score, d.code, d.name_gu))
    for v, t in live:
        if not any(c[1] == v for c in candidates):
            candidates.append((name_score(q, t), v, t))
    return _pick(q, candidates, "district", "anyror districts")


def resolve_option(query: str, options: Iterable[tuple[str, str]], what: str,
                   list_cmd: str) -> tuple[str, str]:
    """Resolve a taluka or village against live (value, text) options."""
    q = str(query).strip()
    opts = [(v, t) for v, t in options if v not in ("", "0", "-1")]
    if not opts:
        raise NotFound(f"The portal returned no {what} options.")
    qa = to_ascii_digits(q)
    for v, t in opts:  # code or exact text
        if q in (v, t) or qa == to_ascii_digits(v):
            return v, t
    candidates = [(name_score(q, t), v, t) for v, t in opts]
    return _pick(q, candidates, what, list_cmd)


def _pick(q: str, candidates: list[tuple[float, str, str]], what: str,
          list_cmd: str) -> tuple[str, str]:
    candidates.sort(key=lambda c: -c[0])
    best = candidates[0] if candidates else (0.0, "", "")
    close = [c for c in candidates if c[0] >= 0.8]
    suggestions = [{"code": v, "name": t, "score": round(s, 2)}
                   for s, v, t in candidates[:8]]
    if best[0] >= 0.95 and not (len(close) > 1 and close[1][0] >= 0.95):
        return best[1], best[2]
    if best[0] >= 0.8 and (len(close) == 1 or close[0][0] - close[1][0] >= 0.08):
        return best[1], best[2]
    if len(close) > 1:
        raise Ambiguous(
            f"'{q}' matches several {what} names; pass the code instead.",
            hint=f"Run '{list_cmd}' to see codes.", details={"candidates": suggestions})
    raise NotFound(f"No {what} matches '{q}'.",
                   hint=f"Run '{list_cmd}' to list valid {what} names and codes.",
                   details={"closest": suggestions[:5]})
