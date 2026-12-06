"""A local stand-in for AnyRoR's rural land record page, for end-to-end tests.

It mimics what the CLI relies on: an ASP.NET WebForms page with
``__VIEWSTATE``, auto-postback cascading dropdowns (record type -> district
-> taluka -> village -> service fields), an inline base64 captcha, a
"Capcha is not matched" alert with a fresh captcha on a wrong answer,
results rendered in-page, behind a redirect, or as a paged GridView, and
the firewall block page. Control names and record-type codes follow the
live portal; the land data is invented.

Run standalone for manual poking:  python -m cli_anything.anyror.tests.fake_portal 8765
"""

from __future__ import annotations

import base64
import html
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

P = "ctl00$ContentPlaceHolder1$"

# 1x1 PNG; the "captcha text" lives server-side.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")

RECORD_TYPES = [
    ("0", "Select (પસંદ કરો)"), ("13", "e-CHAVDI (ઈ-ચાવડી) "),
    ("15", "KNOW CLOSED SURVEY NO DETAIL (બીનખેતી હુકમથી બંધ થયેલ સરવે નંબરની વિગતો જાણવા)"),
    ("11", "OLD SCANNED VF-7/12 DETAILS (જૂના સ્કેન કરેલ ગા.ન. ૭/૧૨ ની વિગતો)"),
    ("6", "OLD SCANNED VF-6 ENTRY DETAILS (જૂના સ્કેન કરેલ હક્ક પત્રક ગા.ન. ૬ ની વિગતો)"),
    ("1", "VF-7 SURVEY NO DETAILS (ગા.ન. ૭ ની વિગતો)"),
    ("2", "VF-8A KHATA DETAILS (ગા.ન. ૮અ ની વિગતો)"),
    ("3", "VF-6 ENTRY DETAILS (હક્ક પત્રક ગા.ન. ૬ ની વિગતો)"),
    ("4", "135-D NOTICE FOR MUTATION (હક્ક પત્રક ફેરફાર માટે ૧૩૫-ડી નોટીસ)"),
    ("5", "NEW SURVEY NO FROM OLD FOR PROMULGATED VILLAGE (પ્રમોલગેશન થયેલ ગામ માટે જુના સરવે નંબર પરથી નવો સરવે નંબર)"),
    ("7", "ENTRY LIST BY MONTH-YEAR (વર્ષ અને મહિના મુજબ નોંધોની વિગત)"),
    ("8", "INTEGRATED SURVEY NO DETAILS (સરવે નંબરને લગતી સંપૂર્ણ માહિતી)"),
    ("9", "REVENUE CASE DETAILS (જમીન રેકર્ડ ને લગતા કેસની વિગત)"),
    ("10", "KNOW KHATA BY OWNER NAME (ખાતેદારના નામ પરથી ખાતુ જાણવા)"),
    ("16", "KNOW OWNER DETAILS IN OTHER LANGUAGE (ખાતેદારની વિગતો અન્ય ભાષામાં જાણવા)"),
]
DISTRICTS = [("0", "પસંદ કરો"), ("09", "રાજકોટ"), ("14", "ભાવનગર"), ("15", "આણંદ")]
TALUKAS = {"14": [("03", "સિહોર"), ("05", "પાલીતાણા")],
           "09": [("01", "ગોંડલ")], "15": [("02", "બોરસદ")]}
VILLAGES = {("14", "03"): [("029", "સિહોર - 029"), ("031", "અગિયાળી - 031"),
                           ("040", "અકરી - 040")],
            ("14", "05"): [("011", "પાલીતાણા - 011")],
            ("09", "01"): [("007", "મોવિયા - 007")],
            ("15", "02"): [("012", "દાવોલ - 012")]}
SURVEYS = ["221", "221/p૧", "48/p૪", "100"]
MONTHS = ["જાન્યુઆરી", "ફેબ્રુઆરી", "માર્ચ", "એપ્રિલ", "મે", "જૂન", "જુલાઈ", "ઓગસ્ટ",
          "સપ્ટેમ્બર", "ઓક્ટોબર", "નવેમ્બર", "ડિસેમ્બર"]
CAPTCHAS = ["AB12C", "XY34Z", "QW56E", "RT78Y"]


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def select(name: str, options, chosen: str | None, autopost: bool = True) -> str:
    onchange = (f" onchange=\"javascript:setTimeout('__doPostBack(\\'{P}{name}\\',\\'\\')', 0)\""
                if autopost else "")
    opts = "".join(
        f'<option{" selected=\"selected\"" if v == chosen else ""} value="{esc(v)}">{esc(t)}</option>'
        for v, t in options)
    return (f'<select name="{P}{name}" id="ContentPlaceHolder1_{name}"{onchange}>'
            f"{opts}</select>")


def text_input(name: str, label: str, value: str = "") -> str:
    return (f'<label for="ContentPlaceHolder1_{name}">{esc(label)}</label>'
            f'<input name="{P}{name}" type="text" id="ContentPlaceHolder1_{name}" '
            f'value="{esc(value)}" />')


class Portal:
    """Server-side state shared by handler threads."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict] = {}
        self.waf = False
        self.requests = 0
        self.lock = threading.Lock()

    def captcha_for(self, sid: str, rotate: bool = False) -> str:
        s = self.sessions.setdefault(sid, {"n": 0})
        if rotate:
            s["n"] += 1
        return CAPTCHAS[s["n"] % len(CAPTCHAS)]


def service_fields(code: str, f: dict[str, str]) -> str:
    g = lambda k: f.get(P + k, "")  # noqa: E731
    if code in ("1", "8", "11", "15"):
        return select("ddlSurveyNo", [("-1", "પસંદ કરો")] + [(s, s) for s in SURVEYS],
                      g("ddlSurveyNo"))
    if code == "2":
        return text_input("txtKhataNo", "ખાતા નંબર / Khata No", g("txtKhataNo"))
    if code in ("3", "4", "6"):
        return text_input("txtNoteNo", "નોંધ નંબર / Entry No", g("txtNoteNo"))
    if code == "5":
        return text_input("txtOldSurveyNo", "જુનો સરવે નંબર / Old Survey No",
                          g("txtOldSurveyNo"))
    if code == "7":
        return (select("ddlYear", [("0", "પસંદ કરો"), ("2023", "૨૦૨૩"), ("2024", "૨૦૨૪")],
                       g("ddlYear"), autopost=False)
                + select("ddlMonth", [("0", "પસંદ કરો")] +
                         [(str(i + 1), m) for i, m in enumerate(MONTHS)],
                         g("ddlMonth"), autopost=False))
    if code == "10":
        return text_input("txtOwnerName", "ખાતેદારનું નામ / Owner Name", g("txtOwnerName"))
    return ""


def render_form(portal: Portal, sid: str, f: dict[str, str], *, alert: str = "",
                result: str = "", rotate: bool = False) -> str:
    code = f.get(P + "drpLandRecord", "0")
    dist = f.get(P + "ddlDistrict", "0")
    tal = f.get(P + "ddlTaluka", "0")
    vil = f.get(P + "ddlVillage", "0")
    parts = [select("drpLandRecord", RECORD_TYPES, code)]
    show_d = code != "0"
    parts.append(select("ddlDistrict", DISTRICTS if show_d else [], dist))
    tals = [("0", "પસંદ કરો")] + TALUKAS.get(dist, []) if show_d and dist != "0" else []
    parts.append(select("ddlTaluka", tals, tal))
    vils = [("0", "પસંદ કરો")] + VILLAGES.get((dist, tal), []) \
        if tals and tal != "0" else []
    parts.append(select("ddlVillage", vils, vil))
    captcha = ""
    if vils and vil != "0":
        parts.append('<div id="ContentPlaceHolder1_divSurvayno_khatano">'
                     + service_fields(code, f) + "</div>")
        portal.captcha_for(sid, rotate)
        captcha = (f'<img id="ContentPlaceHolder1_i_captcha_1" '
                   f'src="data:image/png;base64,{base64.b64encode(PNG).decode()}" />'
                   f'<input name="{P}txt_captcha_1" type="text" '
                   f'id="ContentPlaceHolder1_txt_captcha_1" />')
    script = f"<script type=\"text/javascript\">alert('{alert}');</script>" if alert else ""
    viewstate = base64.b64encode(f"vs|{code}|{dist}|{tal}|{vil}".encode()).decode()
    return f"""<!DOCTYPE html><html><head><title>AnyRoR</title></head><body>
<nav><a href="Default.aspx">Home</a></nav>
<form method="post" action="./LandRecordRural.aspx" id="form1">
<input type="hidden" name="__EVENTTARGET" id="__EVENTTARGET" value="" />
<input type="hidden" name="__EVENTARGUMENT" id="__EVENTARGUMENT" value="" />
<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="{viewstate}" />
<input type="hidden" name="__VIEWSTATEGENERATOR" id="__VIEWSTATEGENERATOR" value="F9B1E5A2" />
<input type="hidden" name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="ev{len(f)}" />
<div id="ContentPlaceHolder1">
{''.join(parts)}
{captcha}
<input type="submit" name="{P}btnGo" value="Get Record Detail" id="ContentPlaceHolder1_btnGo" />
<input type="submit" name="{P}btnCancel" value="Cancel" id="ContentPlaceHolder1_btnCancel" />
{result}
</div>
</form>{script}</body></html>"""


def vf7_result(survey: str) -> str:
    return f"""<div id="ContentPlaceHolder1_divResult">
<span id="ContentPlaceHolder1_lblSurveyNo">{esc(survey)}</span>
<span id="ContentPlaceHolder1_lblTotalArea">2-12-34 હે.આરે.ચોમી</span>
<span id="ContentPlaceHolder1_lblTenure">જુની શરત</span>
<table id="ContentPlaceHolder1_gvOwner">
<tr><th>ક્રમ</th><th>ખાતેદારનું નામ</th><th>નોંધ નંબર</th></tr>
<tr><td>1</td><td>પટેલ રમેશભાઈ કાનજીભાઈ</td><td>5123</td></tr>
<tr><td>2</td><td>પટેલ સુરેશભાઈ કાનજીભાઈ<br/>(સંયુક્ત)</td><td>5123</td></tr>
</table></div>"""


def integrated_page(survey: str) -> str:
    return f"""<!DOCTYPE html><html><head><title>Survey No Detail</title></head><body>
<div id="printableArea">
<span id="lblVillage">સિહોર</span><span id="lblSurvey">{esc(survey)}</span>
<table id="tblKhata"><tr><th>ખાતા નંબર</th><th>ક્ષેત્રફળ</th></tr>
<tr><td>1043</td><td>2-12-34</td></tr></table>
<table id="tblEntries"><tr><th>નોંધ નંબર</th><th>તારીખ</th><th>પ્રકાર</th></tr>
<tr><td>5123</td><td>12/03/2019</td><td>વારસાઈ</td></tr>
<tr><td>6001</td><td>01/08/2022</td><td>બોજો</td></tr></table>
<a href="../oldvf712_docs/PDFView1.aspx?detail=abc">Old 7/12 scan</a>
</div></body></html>"""


def entry_grid(page: int) -> str:
    rows = {1: [("101", "02/03/2024", "વેચાણ"), ("102", "05/03/2024", "વારસાઈ")],
            2: [("103", "21/03/2024", "બોજો")]}[page]
    body = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td></tr>" for a, b, c in rows)
    other = 2 if page == 1 else 1
    pager = (f'<tr><td colspan="3"><table><tr><td><a href="javascript:__doPostBack('
             f"'{P}gvEntry','Page${other}')\">{other}</a></td></tr></table></td></tr>")
    return (f'<table id="ContentPlaceHolder1_gvEntry"><tr><th>નોંધ નંબર</th>'
            f"<th>તારીખ</th><th>ફેરફારનો પ્રકાર</th></tr>{body}{pager}</table>")


class Handler(BaseHTTPRequestHandler):
    portal: Portal

    def log_message(self, *args) -> None:  # quiet
        pass

    def _sid(self) -> tuple[str, bool]:
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "ASP.NET_SessionId" and v in self.portal.sessions:
                return v, False
        sid = secrets.token_hex(8)
        self.portal.sessions[sid] = {"n": 0}
        return sid, True

    def _send(self, body: str, sid: str, new: bool, status: int = 200,
              headers: dict | None = None) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if new:
            self.send_header("Set-Cookie", f"ASP.NET_SessionId={sid}; path=/; HttpOnly")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _block(self) -> None:
        body = ("<html><head><title>Web Page Blocked</title></head><body>"
                "<h1>Web Page Blocked!</h1><p>Attack ID: 20000051</p></body></html>")
        self._send(body, "", False, 200)

    def do_GET(self) -> None:  # noqa: N802
        self.portal.requests += 1
        if self.portal.waf:
            return self._block()
        sid, new = self._sid()
        path = urlparse(self.path).path
        if path.endswith("LandRecordRural.aspx"):
            return self._send(render_form(self.portal, sid, {}), sid, new)
        if path.endswith("InfoSurveyNoDetail.aspx"):
            survey = self.portal.sessions[sid].get("survey", "?")
            return self._send(integrated_page(survey), sid, new)
        self._send("<html><body>not found</body></html>", sid, new, 404)

    def do_POST(self) -> None:  # noqa: N802
        self.portal.requests += 1
        if self.portal.waf:
            return self._block()
        sid, new = self._sid()
        length = int(self.headers.get("Content-Length", 0))
        raw = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
        f = {k: v[-1] for k, v in raw.items()}
        if "__VIEWSTATE" not in f or "__EVENTVALIDATION" not in f:
            return self._send("<html><body>Validation of viewstate MAC failed"
                              "</body></html>", sid, new, 500)
        target = f.get("__EVENTTARGET", "")
        if target == P + "drpLandRecord":
            f = {k: v for k, v in f.items() if k == P + "drpLandRecord" or k.startswith("__")}
        if target == P + "ddlDistrict":
            f.pop(P + "ddlTaluka", None)
            f.pop(P + "ddlVillage", None)
        if target == P + "ddlTaluka":
            f.pop(P + "ddlVillage", None)
        if target == P + "gvEntry":
            page = int(f.get("__EVENTARGUMENT", "Page$1").split("$")[1])
            return self._send(render_form(self.portal, sid, f, result=entry_grid(page)),
                              sid, new)
        if P + "btnGo" not in f:
            return self._send(render_form(self.portal, sid, f), sid, new)

        # ---- final submit
        expected = self.portal.captcha_for(sid)
        if f.get(P + "txt_captcha_1", "").strip().upper() != expected:
            return self._send(render_form(
                self.portal, sid, f, rotate=True,
                alert="Capcha is not matched. કેપ્ચા બરાબર નથી ફરીથી ટાઇપ કરો."), sid, new)
        self.portal.captcha_for(sid, rotate=True)
        code = f.get(P + "drpLandRecord")
        survey = f.get(P + "ddlSurveyNo", "")
        if survey == "100" or f.get(P + "txtKhataNo") == "999":
            return self._send(render_form(self.portal, sid, f, alert="No Record Found"),
                              sid, new)
        if code == "8":
            self.portal.sessions[sid]["survey"] = survey
            return self._send("", sid, new, 302,
                              {"Location": "Information_pages/InfoSurveyNoDetail.aspx"})
        if code == "7":
            if f.get(P + "ddlYear") in ("", "0") or f.get(P + "ddlMonth") in ("", "0"):
                return self._send(render_form(self.portal, sid, f,
                                              alert="Please select year and month"), sid, new)
            return self._send(render_form(self.portal, sid, f, result=entry_grid(1)),
                              sid, new)
        if code == "1":
            return self._send(render_form(self.portal, sid, f, result=vf7_result(survey)),
                              sid, new)
        # Generic: echo every service field back as labelled spans.
        spans = "".join(f'<span id="ContentPlaceHolder1_lbl{k.split("$")[-1].removeprefix("txt")}">{esc(v)}</span>'
                        for k, v in f.items() if k.startswith(P) and v and "captcha" not in k
                        and not k.endswith("btnGo"))
        return self._send(render_form(self.portal, sid, f,
                                      result=f'<div id="ContentPlaceHolder1_divResult">'
                                             f'{spans}<table id="tblGeneric"><tr><th>Key</th>'
                                             f'<th>Value</th></tr><tr><td>service</td>'
                                             f'<td>{esc(code or "")}</td></tr></table></div>'),
                          sid, new)


def start(port: int = 0) -> tuple[ThreadingHTTPServer, Portal, str]:
    portal = Portal()
    handler = type("H", (Handler,), {"portal": portal})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, portal, f"http://127.0.0.1:{server.server_address[1]}/"


if __name__ == "__main__":
    srv, _, url = start(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
    print(f"fake AnyRoR at {url}LandRecordRural.aspx  (captchas: {CAPTCHAS})")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
