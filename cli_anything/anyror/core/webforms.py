"""Parse ASP.NET WebForms pages: hidden state, controls, captcha, alerts.

AnyRoR is an ASP.NET WebForms site. Every interaction is a POST of the whole
form back to the same URL, carrying ``__VIEWSTATE`` / ``__EVENTVALIDATION``
and naming the control that changed in ``__EVENTTARGET``. ``Page`` turns one
HTML response into the pieces needed to build the next POST, and lists the
form's visible controls so the CLI can discover what a service asks for
instead of hard-coding it.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from .text import to_ascii_digits

WAF_MARKERS = ("Web Page Blocked", "Attack ID", "The requested URL was rejected",
               "Request Rejected", "FortiWeb")

CAPTCHA_REJECT_MARKERS = ("capcha is not matched", "captcha is not matched",
                          "invalid captcha", "કેપ્ચા બરાબર નથી", "બરાબર નથી")

NO_RECORD_MARKERS = ("no record found", "record not found", "no data found",
                     "રેકોર્ડ મળેલ નથી", "માહિતી ઉપલબ્ધ નથી", "વિગત ઉપલબ્ધ નથી",
                     "data not available", "not available")

# Option values that mean "nothing chosen".
PLACEHOLDER_VALUES = {"", "0", "-1", "--select--", "select"}
_PLACEHOLDER_TEXT = re.compile(r"^\s*(--\s*)?(select|પસંદ\s*કરો)", re.I)


@dataclass
class Option:
    value: str
    text: str
    selected: bool = False

    @property
    def is_placeholder(self) -> bool:
        return (self.value.strip().lower() in PLACEHOLDER_VALUES
                or bool(_PLACEHOLDER_TEXT.match(self.text)))

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "text": self.text}


@dataclass
class Control:
    name: str
    id: str
    kind: str                      # select | text | textarea | radio | checkbox
    label: str = ""
    options: list[Option] = field(default_factory=list)
    value: str = ""
    autopostback: bool = False
    visible: bool = True
    disabled: bool = False

    @property
    def short_id(self) -> str:
        """``ContentPlaceHolder1_ddlTaluka`` -> ``ddlTaluka``."""
        base = self.id or self.name
        return re.split(r"[_$]", base)[-1] if base else ""

    @property
    def real_options(self) -> list[Option]:
        return [o for o in self.options if not o.is_placeholder]

    def to_dict(self, max_options: int | None = 200) -> dict[str, Any]:
        opts = self.real_options
        d: dict[str, Any] = {
            "name": self.name,
            "id": self.short_id,
            "kind": self.kind,
            "label": self.label,
            "autopostback": self.autopostback,
        }
        if self.kind in ("select", "radio"):
            d["option_count"] = len(opts)
            shown = opts if max_options is None else opts[:max_options]
            d["options"] = [o.to_dict() for o in shown]
            if max_options is not None and len(opts) > max_options:
                d["options_truncated"] = True
        if self.value:
            d["value"] = self.value
        return d


@dataclass
class Captcha:
    image: bytes | None
    image_url: str | None
    input_name: str | None
    mime: str = "image/png"

    @property
    def extension(self) -> str:
        return {"image/jpeg": "jpg", "image/gif": "gif"}.get(self.mime, "png")


def _is_hidden_style(tag: Tag) -> bool:
    node: Any = tag
    while isinstance(node, Tag):
        style = (node.get("style") or "").replace(" ", "").lower()
        if "display:none" in style or "visibility:hidden" in style:
            return True
        if node.has_attr("hidden"):
            return True
        node = node.parent
    return False


def _clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


class Page:
    """One HTML response from an ASP.NET WebForms page."""

    def __init__(self, html: str, url: str):
        self.html = html
        self.url = url
        self.soup = BeautifulSoup(html, "html.parser")
        self.form = self.soup.find("form") or self.soup

    # ------------------------------------------------------------ state
    @property
    def action_url(self) -> str:
        action = self.form.get("action") if isinstance(self.form, Tag) else None
        return urljoin(self.url, action) if action else self.url

    def hidden_fields(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for inp in self.form.find_all("input"):
            if (inp.get("type") or "").lower() == "hidden" and inp.get("name"):
                out[inp["name"]] = inp.get("value", "")
        for name in ("__EVENTTARGET", "__EVENTARGUMENT", "__LASTFOCUS"):
            out.setdefault(name, "")
        return out

    @property
    def is_webforms(self) -> bool:
        return "__VIEWSTATE" in self.html

    # ------------------------------------------------------------ controls
    def _label_for(self, tag: Tag) -> str:
        tid = tag.get("id")
        if tid:
            lab = self.soup.find("label", attrs={"for": tid})
            if lab:
                return _clean(lab.get_text(" "))
        # Fall back to the nearest preceding text-bearing label/span/td.
        prev = tag.find_previous(["label", "span", "td", "th", "b", "strong"])
        if prev is not None:
            text = _clean(prev.get_text(" "))
            if text and len(text) < 120 and not prev.find(["select", "input"]):
                return text
        return ""

    def controls(self, include_hidden: bool = False) -> list[Control]:
        out: list[Control] = []
        seen_radio: dict[str, Control] = {}
        for tag in self.form.find_all(["select", "input", "textarea"]):
            name = tag.get("name")
            if not name:
                continue
            visible = not _is_hidden_style(tag)
            if not visible and not include_hidden:
                continue
            onchange = (tag.get("onchange") or "") + (tag.get("onclick") or "")
            auto = "__doPostBack" in onchange or "setTimeout('__doPostBack" in onchange
            disabled = tag.has_attr("disabled")
            if tag.name == "select":
                opts = [Option(o.get("value", _clean(o.get_text())), _clean(o.get_text()),
                               o.has_attr("selected"))
                        for o in tag.find_all("option")]
                selected = next((o.value for o in opts if o.selected), "")
                out.append(Control(name, tag.get("id", ""), "select",
                                   self._label_for(tag), opts, selected, auto,
                                   visible, disabled))
            elif tag.name == "textarea":
                out.append(Control(name, tag.get("id", ""), "textarea",
                                   self._label_for(tag), value=_clean(tag.get_text()),
                                   visible=visible, disabled=disabled))
            else:
                typ = (tag.get("type") or "text").lower()
                if typ in ("text", "number", "tel", "search", ""):
                    out.append(Control(name, tag.get("id", ""), "text",
                                       self._label_for(tag), value=tag.get("value", ""),
                                       autopostback=auto, visible=visible,
                                       disabled=disabled))
                elif typ == "radio":
                    ctl = seen_radio.get(name)
                    if ctl is None:
                        ctl = Control(name, tag.get("id", ""), "radio",
                                      self._label_for(tag), autopostback=auto,
                                      visible=visible, disabled=disabled)
                        seen_radio[name] = ctl
                        out.append(ctl)
                    lab = self.soup.find("label", attrs={"for": tag.get("id")}) \
                        if tag.get("id") else None
                    text = _clean(lab.get_text(" ")) if lab else tag.get("value", "")
                    ctl.options.append(Option(tag.get("value", ""), text,
                                              tag.has_attr("checked")))
                    if tag.has_attr("checked"):
                        ctl.value = tag.get("value", "")
                    ctl.autopostback = ctl.autopostback or auto
                elif typ == "checkbox":
                    out.append(Control(name, tag.get("id", ""), "checkbox",
                                       self._label_for(tag),
                                       value="on" if tag.has_attr("checked") else "",
                                       autopostback=auto, visible=visible,
                                       disabled=disabled))
        return out

    def control(self, short_or_full: str) -> Control | None:
        want = short_or_full.lower()
        for c in self.controls(include_hidden=True):
            if want in (c.name.lower(), (c.id or "").lower(), c.short_id.lower()):
                return c
        return None

    def buttons(self) -> list[tuple[str, str]]:
        out = []
        for tag in self.form.find_all(["input", "button"]):
            typ = (tag.get("type") or ("submit" if tag.name == "button" else "")).lower()
            if typ in ("submit", "image") and tag.get("name"):
                out.append((tag["name"], tag.get("value") or _clean(tag.get_text())))
        return out

    def submit_button(self) -> tuple[str, str] | None:
        btns = self.buttons()
        skip = re.compile(r"cancel|reset|clear|back|logout|refresh|રદ", re.I)
        prefer = re.compile(r"btnGo|get|detail|search|submit|show|view|વિગત|શોધ", re.I)
        for name, value in btns:
            if prefer.search(name + " " + value) and not skip.search(name + " " + value):
                return name, value
        for name, value in btns:
            if not skip.search(name + " " + value) and "captcha" not in name.lower():
                return name, value
        return None

    # ------------------------------------------------------------ captcha
    def captcha(self) -> Captcha | None:
        img = None
        for cand in self.soup.find_all("img"):
            ident = " ".join(str(cand.get(a, "")) for a in ("id", "name", "src", "class"))
            if re.search(r"captcha|capcha", ident, re.I):
                img = cand
                break
        inp = None
        for cand in self.form.find_all("input"):
            ident = f"{cand.get('id', '')} {cand.get('name', '')}"
            typ = (cand.get("type") or "text").lower()
            if re.search(r"captcha|capcha", ident, re.I) and typ in ("text", ""):
                inp = cand
                break
        if img is None and inp is None:
            return None
        data, url, mime = None, None, "image/png"
        if img is not None:
            src = img.get("src", "")
            m = re.match(r"data:(image/[a-z+]+);base64,(.*)$", src, re.S)
            if m:
                mime = m.group(1)
                payload = re.sub(r"\s+", "", m.group(2))
                data = base64.b64decode(payload) if payload else None
            elif src:
                url = urljoin(self.url, src)
        return Captcha(data, url, inp.get("name") if inp is not None else None, mime)

    # ------------------------------------------------------------ messages
    def alerts(self) -> list[str]:
        msgs = []
        for script in self.soup.find_all("script"):
            body = script.string or script.get_text() or ""
            for m in re.finditer(r"alert\(\s*(['\"])(.*?)\1\s*\)", body, re.S):
                msgs.append(_clean(m.group(2).replace("\\n", " ")))
        # Some pages show errors in a label instead of a JS alert.
        for tag in self.soup.find_all(["span", "div", "label"], id=re.compile(
                r"lblMsg|lblError|lblMessage|ErrorMsg|lblmsg", re.I)):
            t = _clean(tag.get_text(" "))
            if t:
                msgs.append(t)
        return msgs

    def redirect_target(self) -> str | None:
        """A result page opened by script (window.open / location.href)."""
        for script in self.soup.find_all("script"):
            body = script.string or script.get_text() or ""
            m = re.search(r"window\.open\(\s*['\"]([^'\"]+)['\"]", body) or \
                re.search(r"(?:window\.|document\.)?location(?:\.href)?\s*=\s*['\"]([^'\"]+)['\"]",
                          body)
            if m and not m.group(1).startswith("javascript:"):
                return urljoin(self.url, m.group(1))
        return None

    def is_waf_block(self) -> bool:
        return is_waf_block(self.html)

    def captcha_rejected(self) -> bool:
        low = " ".join(self.alerts()).lower()
        return any(m in low for m in CAPTCHA_REJECT_MARKERS)

    def no_record_message(self) -> str | None:
        for msg in self.alerts():
            low = msg.lower()
            if any(m in low for m in NO_RECORD_MARKERS):
                return msg
        return None

    # ------------------------------------------------------------ pager
    def pager_targets(self) -> list[tuple[str, str]]:
        """GridView pager postbacks as (event_target, 'Page$N')."""
        out = []
        for a in self.soup.find_all("a", href=True):
            m = re.search(r"__doPostBack\('([^']+)','(Page\$\d+)'\)", a["href"])
            if m and (m.group(1), m.group(2)) not in out:
                out.append((m.group(1), m.group(2)))
        return out


def is_waf_block(html: str) -> bool:
    head = html[:20000]
    return any(m in head for m in WAF_MARKERS)


def match_option(ctl: Control, wanted: str) -> Option | None:
    """Exact option match on value or text (digits normalised)."""
    w = str(wanted).strip()
    wa = to_ascii_digits(w).lower()
    for o in ctl.real_options:
        if o.value == w or o.text == w:
            return o
    for o in ctl.real_options:
        if to_ascii_digits(o.value).lower() == wa or to_ascii_digits(o.text).lower() == wa:
            return o
    return None
