"""Catalogue of AnyRoR services.

Rural services are the options of the ``drpLandRecord`` dropdown on
``LandRecordRural.aspx`` (option values captured from the live site,
October 2026). Each service then asks for its own extra fields (survey
number, khata number, entry number, month and year, owner name...). Those
fields are *discovered from the live page*, and ``params`` below only says
which user parameter is expected to fill them, so a portal-side change of
control IDs does not break the CLI.

``match`` is a guard: before selecting an option by value the CLI checks
that the option text still looks like this service, so a renumbering on the
portal produces a clear ``layout_changed`` error instead of a wrong record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .errors import NotFound

# Parameter name -> regex over the control's id/name/label that it fills.
PARAM_HINTS: dict[str, str] = {
    "survey": r"surv|sarv|survay|sno\b|ddlSurvey|txtSurvey|સર્વે|સરવે|blockno|block",
    "old_survey": r"old|juna|જુના|surv|sarv|survay",
    "khata": r"khata|khatano|ખાતા",
    "entry": r"note|nondh|entry|mutation|નોંધ",
    "year": r"year|yr\b|varsh|વર્ષ",
    "month": r"month|mnth|mahino|માસ|મહિન",
    "owner": r"owner|name|khatedar|ખાતેદાર|નામ",
    "case": r"case|kes|કેસ",
    "language": r"lang|bhasha|ભાષા",
}


@dataclass(frozen=True)
class Param:
    name: str
    help: str
    required: bool = True


@dataclass(frozen=True)
class Service:
    id: str
    portal: str                 # rural | urban | verify
    title: str
    title_gu: str
    description: str
    code: str | None = None     # drpLandRecord option value (rural)
    match: str | None = None    # regex the option text must satisfy
    params: tuple[Param, ...] = field(default_factory=tuple)
    aliases: tuple[str, ...] = ()
    verified: bool = True       # form layout seen on the live site

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "portal": self.portal,
            "title": self.title,
            "title_gu": self.title_gu,
            "description": self.description,
            "code": self.code,
            "params": [{"name": p.name, "help": p.help, "required": p.required}
                       for p in self.params],
            "aliases": list(self.aliases),
            "layout_verified": self.verified,
        }


_SURVEY = Param("survey", "Survey / block number, e.g. 221, 221/1, 221/p1, 221 paiki 1")
_KHATA = Param("khata", "Khata (account) number, e.g. 1043")
_ENTRY = Param("entry", "Entry (nondh / mutation) number, e.g. 5123")

SERVICES: tuple[Service, ...] = (
    Service("vf7", "rural", "VF-7 Survey No Details", "ગા.ન. ૭ ની વિગતો",
            "Village Form 7 (the '7' of 7/12): owners, occupants, area, tenure, "
            "rights and encumbrances for one survey number.",
            code="1", match=r"VF-?7 SURVEY|ગા\.ન\. ૭ ની", params=(_SURVEY,),
            aliases=("712", "7-12", "7/12", "satbara", "survey")),
    Service("vf8a", "rural", "VF-8A Khata Details", "ગા.ન. ૮અ ની વિગતો",
            "Village Form 8A: all land held under one khata (account), with "
            "survey numbers, areas and assessment.",
            code="2", match=r"8A|૮અ", params=(_KHATA,),
            aliases=("8a", "khata")),
    Service("vf6", "rural", "VF-6 Entry Details", "હક્ક પત્રક ગા.ન. ૬ ની વિગતો",
            "Village Form 6 (mutation register / hakk patrak) entry: the "
            "transaction, parties, date and certification status.",
            code="3", match=r"VF-?6 ENTRY|ગા\.ન\. ૬ ની વિગતો", params=(_ENTRY,),
            aliases=("mutation", "nondh", "hakk-patrak")),
    Service("notice-135d", "rural", "135-D Notice for Mutation",
            "હક્ક પત્રક ફેરફાર માટે ૧૩૫-ડી નોટીસ",
            "The section 135-D notice issued to interested parties for a "
            "mutation entry.",
            code="4", match=r"135-?D|૧૩૫", params=(_ENTRY,),
            aliases=("135d", "135-d", "notice")),
    Service("old-to-new-survey", "rural",
            "New Survey No from Old (Promulgated Village)",
            "જુના સરવે નંબર પરથી નવો સરવે નંબર",
            "For villages re-surveyed and promulgated: the new survey "
            "number(s) that replaced an old survey number.",
            code="5", match=r"PROMULGAT|જુના સરવે નંબર પરથી નવો",
            params=(Param("old_survey", "Old (pre-promulgation) survey number"),),
            aliases=("old-new", "promulgation", "resurvey")),
    Service("old-vf6-scanned", "rural", "Old Scanned VF-6 Entry Details",
            "જૂના સ્કેન કરેલ હક્ક પત્રક ગા.ન. ૬ ની વિગતો",
            "Scanned images of old handwritten VF-6 mutation entries.",
            code="6", match=r"OLD SCANNED VF-?6|જૂના સ્કેન કરેલ હક્ક", params=(_ENTRY,),
            aliases=("old-vf6", "scanned-vf6"), verified=False),
    Service("entry-list", "rural", "Entry List by Month-Year",
            "વર્ષ અને મહિના મુજબ નોંધોની વિગત",
            "All mutation entries recorded in a village in one month.",
            code="7", match=r"ENTRY LIST BY MONTH|વર્ષ અને મહિના",
            params=(Param("year", "Year, e.g. 2024"),
                    Param("month", "Month 1-12 or name, e.g. 3 or March")),
            aliases=("entries", "monthly-entries")),
    Service("integrated", "rural", "Integrated Survey No Details",
            "સરવે નંબરને લગતી સંપૂર્ણ માહિતી",
            "Everything about one survey number on one page: VF-7, VF-12 crop "
            "details, khata (VF-8A), linked mutation entries and cases.",
            code="8", match=r"INTEGRATED|સંપૂર્ણ માહિતી", params=(_SURVEY,),
            aliases=("full", "complete", "all")),
    Service("revenue-case", "rural", "Revenue Case Details",
            "જમીન રેકર્ડ ને લગતા કેસની વિગત",
            "Revenue court cases (RTS / appeals) concerning land records of "
            "a village or survey number.",
            code="9", match=r"REVENUE CASE|કેસની વિગત",
            params=(Param("survey", "Survey number, if the form asks for it", False),
                    Param("case", "Case number or case type, if the form asks", False)),
            aliases=("case", "cases", "rts"), verified=False),
    Service("khata-by-owner", "rural", "Know Khata by Owner Name",
            "ખાતેદારના નામ પરથી ખાતુ જાણવા",
            "Find khata numbers in a village by the owner's name (search text "
            "is usually typed in Gujarati).",
            code="10", match=r"KHATA BY OWNER|ખાતેદારના નામ પરથી",
            params=(Param("owner", "Owner name (Gujarati gives best results)"),),
            aliases=("owner", "owner-search", "name-search")),
    Service("old-vf712-scanned", "rural", "Old Scanned VF-7/12 Details",
            "જૂના સ્કેન કરેલ ગા.ન. ૭/૧૨ ની વિગતો",
            "Scanned images of old handwritten 7/12 records for a survey number.",
            code="11", match=r"OLD SCANNED VF-?7|૭/૧૨", params=(_SURVEY,),
            aliases=("old-712", "scanned-712"), verified=False),
    Service("e-chavdi", "rural", "e-Chavdi", "ઈ-ચાવડી",
            "e-Chavdi village registers (village accounts kept by the talati).",
            code="13", match=r"CHAVDI|ચાવડી", params=(),
            aliases=("chavdi",), verified=False),
    Service("closed-survey", "rural", "Closed Survey No Detail (NA order)",
            "બીનખેતી હુકમથી બંધ થયેલ સરવે નંબરની વિગતો",
            "Survey numbers closed in land records because of a "
            "non-agricultural (NA) conversion order.",
            code="15", match=r"CLOSED SURVEY|બંધ થયેલ", params=(
                Param("survey", "Survey number, if the form asks for it", False),),
            aliases=("na", "na-order", "closed"), verified=False),
    Service("owner-other-language", "rural", "Owner Details in Other Language",
            "ખાતેદારની વિગતો અન્ય ભાષામાં",
            "Owner names of a khata/survey transliterated into another "
            "language (e.g. English).",
            code="16", match=r"OTHER LANGUAGE|અન્ય ભાષામાં",
            params=(Param("survey", "Survey number, if the form asks for it", False),
                    Param("khata", "Khata number, if the form asks for it", False),
                    Param("language", "Target language, if the form asks", False)),
            aliases=("english-names", "transliterate"), verified=False),
    Service("property-card", "urban", "Urban Property Card (e-Milkat)",
            "શહેરી મિલકત કાર્ડ",
            "Property card for land inside city survey limits: holder, tenure, "
            "area and encumbrances. Form fields (district, city survey office, "
            "ward, survey/sheet number) are discovered from the live page; use "
            "'anyror form' with --page urban.",
            params=(), aliases=("urban", "milkat", "e-milkat"), verified=False),
    Service("ror-verify", "verify", "Verify Digitally Signed RoR",
            "ડિજિટલ સહી વાળા ૭/૧૨ ની ખરાઈ",
            "Check that a digitally signed 7/12 / 8A copy is genuine using the "
            "verification code printed on it. Use 'anyror form' with "
            "--page verify.",
            params=(), aliases=("verify",), verified=False),
)

_BY_ID = {s.id: s for s in SERVICES}


def get_service(name: str) -> Service:
    key = name.strip().lower().replace("_", "-").replace(" ", "-")
    for k in (key, key.replace("-", "")):
        if k in _BY_ID:
            return _BY_ID[k]
    for s in SERVICES:  # a bare number is the portal's own option code
        if key == (s.code or "").lower():
            return s
    for s in SERVICES:
        if key in s.aliases or key.replace("-", "") in (a.replace("-", "") for a in s.aliases):
            return s
    raise NotFound(f"Unknown service '{name}'.",
                   hint="Run 'anyror services' to list service ids.",
                   details={"services": [s.id for s in SERVICES]})


def rural_services() -> list[Service]:
    return [s for s in SERVICES if s.portal == "rural"]


def option_matches(service: Service, text: str) -> bool:
    return not service.match or bool(re.search(service.match, text, re.I))
