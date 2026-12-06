"""The lookup engine: walk AnyRoR's cascading forms, then submit with a captcha.

``FormWalker`` is a generic ASP.NET WebForms driver (set a control -> post
back -> read the new page). ``rural_prepare`` uses it for the rural land
record services; ``form_prepare`` exposes it for any other page (urban
property cards, RoR verification). Both stop at the captcha and hand over to
``finish`` (directly, or later through a saved session).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from .client import AnyRoRClient
from .config import Config
from .errors import (CaptchaRejected, InvalidInput, LayoutChanged,
                     NotFound, PortalError, SessionExpired)
from .locations import resolve_district, resolve_option
from .results import merge_pages, parse_result
from .services import PARAM_HINTS, Service, get_service, option_matches
from .sessions import SessionStore
from .text import name_score, survey_key, survey_loose_key, to_ascii_digits
from .webforms import Control, Option, Page, match_option

CASCADE = ("drpLandRecord", "ddlDistrict", "ddlTaluka", "ddlVillage")
_CASCADE_RE = re.compile("|".join(CASCADE), re.I)


class InputRequired(Exception):
    """Not an error: the form needs values the caller did not give."""

    def __init__(self, message: str, controls: list[Control], hint: str,
                 unused: dict[str, str] | None = None):
        super().__init__(message)
        self.message = message
        self.controls = controls
        self.hint = hint
        self.unused = unused or {}


# ---------------------------------------------------------------------------
# Generic walker
# ---------------------------------------------------------------------------

class FormWalker:
    def __init__(self, client: AnyRoRClient, page: Page,
                 values: dict[str, str] | None = None):
        self.client = client
        self.page = page
        self.values: dict[str, str] = dict(values or {})
        self.trail: list[dict[str, str]] = []

    @classmethod
    def open(cls, client: AnyRoRClient, url: str) -> "FormWalker":
        page = client.get(url)
        if not page.is_webforms:
            raise LayoutChanged(f"{url} is not an ASP.NET form page any more.",
                                details={"url": page.url})
        return cls(client, page)

    def form_data(self, target: str = "", argument: str = "") -> dict[str, str]:
        data = self.page.hidden_fields()
        present = {c.name for c in self.page.controls(include_hidden=True)}
        for k, v in self.values.items():
            if k in present:
                data[k] = v
        data["__EVENTTARGET"] = target
        data["__EVENTARGUMENT"] = argument
        return data

    def set(self, ctl: Control, value: str, text: str = "", postback: bool | None = None
            ) -> None:
        self.values[ctl.name] = value
        self.trail.append({"control": ctl.short_id, "value": value, "text": text or value})
        if postback is None:
            postback = ctl.autopostback
        if postback:
            self.page = self.client.post(self.page.action_url, self.form_data(ctl.name))

    def postback(self, target: str, argument: str = "") -> Page:
        self.page = self.client.post(self.page.action_url, self.form_data(target, argument))
        return self.page

    def require(self, short_id: str) -> Control:
        ctl = self.page.control(short_id)
        if ctl is None:
            alerts = self.page.alerts()
            if alerts:
                raise PortalError(alerts[0], details={"messages": alerts})
            raise LayoutChanged(f"Control '{short_id}' is missing from {self.page.url}.",
                                hint="The portal layout may have changed; try "
                                     "'anyror form inspect' to see the current form.")
        return ctl


# ---------------------------------------------------------------------------
# Matching user values to controls
# ---------------------------------------------------------------------------

_MONTHS = [
    ("1", r"^0?1$|^jan|જાન્યુ"), ("2", r"^0?2$|^feb|ફેબ્રુ"), ("3", r"^0?3$|^mar|માર્ચ"),
    ("4", r"^0?4$|^apr|એપ્રિ"), ("5", r"^0?5$|^may|^મે"), ("6", r"^0?6$|^jun|જૂન|જુન"),
    ("7", r"^0?7$|^jul|જુલા"), ("8", r"^0?8$|^aug|ઓગ"), ("9", r"^0?9$|^sep|સપ્ટે"),
    ("10", r"^10$|^oct|ઓક્ટો|ઓકટો"), ("11", r"^11$|^nov|નવે"), ("12", r"^12$|^dec|ડિસે"),
]


def month_number(value: str) -> str | None:
    v = to_ascii_digits(str(value)).strip().lower()
    for num, pat in _MONTHS:
        if re.search(pat, v, re.I):
            return num
    return None


def choose_option(ctl: Control, value: str, param: str | None) -> Option | None:
    exact = match_option(ctl, value)
    if exact:
        return exact
    opts = ctl.real_options
    if param in ("survey", "old_survey", "khata", "entry", "case"):
        key = survey_key(value)
        for o in opts:
            if survey_key(o.text) == key or survey_key(o.value) == key:
                return o
        loose = survey_loose_key(value)
        hits = [o for o in opts if survey_loose_key(o.text) == loose]
        if len(hits) == 1:
            return hits[0]
        return None
    if param == "month":
        num = month_number(value)
        if num is None:
            return None
        for o in opts:
            if month_number(o.text) == num or to_ascii_digits(o.value).lstrip("0") == num:
                return o
        return opts[int(num) - 1] if len(opts) == 12 else None
    if param == "year":
        v = to_ascii_digits(value).strip()
        for o in opts:
            if to_ascii_digits(o.text).strip() == v or o.value == v:
                return o
        return None
    scored = sorted(((name_score(value, o.text), o) for o in opts), key=lambda x: -x[0])
    if scored and scored[0][0] >= 0.8 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.05):
        return scored[0][1]
    return None


def _param_for(ctl: Control, params: dict[str, str], used: set[str]) -> str | None:
    ident = f"{ctl.short_id} {ctl.name} {ctl.label}"
    # Most specific first: old_survey before survey, khata before owner name...
    order = ["old_survey", "khata", "entry", "year", "month", "case", "language",
             "survey", "owner"]
    for p in order:
        if p in params and p not in used and re.search(PARAM_HINTS[p], ident, re.I):
            if p == "old_survey" and not re.search(r"old|juna|જુના", ident, re.I) \
                    and "survey" in params:
                continue
            return p
    # Fall back: a single unused param and a single unknown control.
    return None


def _field_key(ctl: Control, fields: dict[str, str]) -> str | None:
    for k in fields:
        if k.lower() in (ctl.name.lower(), (ctl.id or "").lower(), ctl.short_id.lower()):
            return k
    return None


def service_controls(page: Page) -> list[Control]:
    """Visible input controls a service added, excluding cascade and captcha."""
    ctls = []
    scoped = any(c.name.startswith("ctl00$ContentPlaceHolder1$")
                 for c in page.controls())
    for c in page.controls():
        if _CASCADE_RE.search(c.name) or re.search(r"captcha|capcha", c.name, re.I):
            continue
        if scoped and not c.name.startswith("ctl00$ContentPlaceHolder1$"):
            continue
        if c.disabled or c.kind == "checkbox":
            continue
        ctls.append(c)
    return ctls


def fill_controls(walker: FormWalker, params: dict[str, str], fields: dict[str, str],
                  *, discover_only: bool = False, max_rounds: int = 8
                  ) -> tuple[list[Control], dict[str, str]]:
    """Fill discovered controls from params/fields, posting back as needed.

    Returns (controls still missing a value, params that matched no control).
    """
    used: set[str] = set()
    used_fields: set[str] = set()  # keys of ``fields`` that matched a control
    done: set[str] = set()
    missing: list[Control] = []
    for _ in range(max_rounds):
        changed = False
        missing = []
        for ctl in service_controls(walker.page):
            if ctl.name in done:
                continue
            fkey = _field_key(ctl, fields)
            raw = fields[fkey] if fkey is not None else None
            param = None
            if fkey is not None:
                used_fields.add(fkey)
            else:
                param = _param_for(ctl, params, used)
                raw = params.get(param) if param else None
            if raw is None and ctl.kind == "select" and len(ctl.real_options) == 1 \
                    and not discover_only:
                opt = ctl.real_options[0]
                walker.set(ctl, opt.value, opt.text)
                done.add(ctl.name)
                changed = True
                break
            if raw is None:
                missing.append(ctl)
                continue
            if discover_only and ctl.kind in ("select", "radio") and not ctl.autopostback:
                # Leave the final selects open so their options can be listed.
                missing.append(ctl)
                continue
            if ctl.kind in ("select", "radio"):
                opt = choose_option(ctl, raw, param)
                if opt is None:
                    sample = [o.text for o in ctl.real_options[:40]]
                    raise NotFound(
                        f"'{raw}' is not an option of {ctl.short_id}"
                        + (f" ({ctl.label})" if ctl.label else "") + ".",
                        hint="Run 'anyror options' with the same location to list "
                             "valid values, then pass one exactly.",
                        details={"control": ctl.short_id,
                                 "option_count": len(ctl.real_options),
                                 "sample_options": sample})
                walker.set(ctl, opt.value, opt.text)
            else:
                walker.set(ctl, raw, raw)
            if param:
                used.add(param)
            done.add(ctl.name)
            changed = True
            break  # page may have changed; rediscover
        if not changed:
            break
    unused = {k: v for k, v in params.items() if k not in used and v}
    unused.update({k: v for k, v in fields.items() if k not in used_fields})
    return missing, unused


# ---------------------------------------------------------------------------
# Rural walk
# ---------------------------------------------------------------------------

@dataclass
class Prepared:
    walker: FormWalker
    service: str
    request: dict[str, Any]
    location: dict[str, Any] = field(default_factory=dict)
    unused: dict[str, str] = field(default_factory=dict)


def _select_service(walker: FormWalker, service: Service) -> Option:
    drp = walker.require("drpLandRecord")
    opt = next((o for o in drp.real_options if o.value == service.code), None)
    if opt is None or not option_matches(service, opt.text):
        moved = next((o for o in drp.real_options if option_matches(service, o.text)), None)
        if moved is None:
            raise LayoutChanged(
                f"The portal no longer lists '{service.title}'.",
                details={"available": [o.text for o in drp.real_options]})
        opt = moved
    walker.set(drp, opt.value, opt.text, postback=True)
    return opt


def walk_location(walker: FormWalker, district: str, taluka: str | None,
                  village: str | None) -> dict[str, Any]:
    loc: dict[str, Any] = {}
    dctl = walker.require("ddlDistrict")
    code, name = resolve_district(district, [(o.value, o.text) for o in dctl.real_options])
    walker.set(dctl, code, name, postback=True)
    loc["district"] = {"code": code, "name": name}
    if taluka is None:
        return loc
    tctl = walker.require("ddlTaluka")
    tcode, tname = resolve_option(taluka, [(o.value, o.text) for o in tctl.real_options],
                                  "taluka", f"anyror talukas --district {code}")
    walker.set(tctl, tcode, tname, postback=True)
    loc["taluka"] = {"code": tcode, "name": tname}
    if village is None:
        return loc
    vctl = walker.require("ddlVillage")
    vcode, vname = resolve_option(
        village, [(o.value, o.text) for o in vctl.real_options], "village",
        f"anyror villages --district {code} --taluka {tcode}")
    walker.set(vctl, vcode, vname, postback=True)
    loc["village"] = {"code": vcode, "name": vname}
    return loc


def rural_prepare(config: Config, service_id: str, district: str, taluka: str,
                  village: str, params: dict[str, str], fields: dict[str, str],
                  *, discover_only: bool = False,
                  client: AnyRoRClient | None = None) -> Prepared:
    service = get_service(service_id)
    if service.portal != "rural":
        raise InvalidInput(f"'{service.id}' is a {service.portal} service; use "
                           f"'anyror form --page {service.portal}'.")
    params = {k: v for k, v in params.items() if v not in (None, "")}
    client = client or AnyRoRClient(config)
    client.check_maintenance()
    walker = FormWalker.open(client, config.rural_url)
    opt = _select_service(walker, service)
    loc = walk_location(walker, district, taluka, village)
    missing, unused = fill_controls(walker, params, fields, discover_only=discover_only)
    request = {"service": service.id, "district": district, "taluka": taluka,
               "village": village, "params": params, "fields": fields}
    prep = Prepared(walker, service.id, request,
                    {**loc, "service_option": opt.text}, unused)
    if discover_only:
        prep.request["discovered"] = missing
        return prep
    required = [c for c in missing if c.kind in ("select", "text", "radio", "textarea")]
    if required:
        expected = ", ".join(f"--{p.name.replace('_', '-')}" for p in service.params) or \
            "--field NAME=VALUE"
        raise InputRequired(
            f"{service.title} needs more input: "
            + ", ".join(c.short_id + (f" ({c.label})" if c.label else "") for c in required),
            required,
            hint=f"Pass {expected}, or set controls directly with --field "
                 f"{required[0].short_id}=VALUE (values from 'options' below).",
            unused=unused)
    return prep


def form_prepare(config: Config, url: str, sets: list[tuple[str, str]],
                 *, client: AnyRoRClient | None = None) -> FormWalker:
    """Open any WebForms page and apply ``--set NAME=VALUE`` steps in order."""
    client = client or AnyRoRClient(config)
    client.check_maintenance()
    walker = FormWalker.open(client, url)
    for name, value in sets:
        ctl = walker.page.control(name)
        if ctl is None:
            raise NotFound(f"No control '{name}' on {walker.page.url}.",
                           details={"controls": [c.short_id for c in walker.page.controls()]})
        if ctl.kind in ("select", "radio"):
            opt = choose_option(ctl, value, None)
            if opt is None:
                raise NotFound(f"'{value}' is not an option of {ctl.short_id}.",
                               details={"options": [o.to_dict() for o in ctl.real_options[:80]]})
            walker.set(ctl, opt.value, opt.text)
        else:
            walker.set(ctl, value)
    return walker


# ---------------------------------------------------------------------------
# Captcha hand-off and submit
# ---------------------------------------------------------------------------

def _captcha_bytes(walker: FormWalker) -> tuple[bytes, str, str | None]:
    cap = walker.page.captcha()
    if cap is None:
        return b"", "png", None
    data = cap.image
    if data is None and cap.image_url:
        data, ctype = walker.client.get_bytes(cap.image_url, referer=walker.page.url)
        ext = "jpg" if "jpeg" in ctype else "gif" if "gif" in ctype else "png"
        return data, ext, cap.input_name
    if not data:
        raise LayoutChanged("The captcha image on the page is empty.")
    return data, cap.extension, cap.input_name


def save_session(config: Config, walker: FormWalker, service: str,
                 request: dict[str, Any], location: dict[str, Any],
                 store: SessionStore | None = None, sid: str | None = None
                 ) -> dict[str, Any]:
    store = store or SessionStore(config)
    config.ensure_dirs()
    sid = sid or store.new_id()
    image, ext, input_name = _captcha_bytes(walker)
    image_path = store.write_captcha(sid, image, ext) if image else None
    button = walker.page.submit_button()
    data = {
        "id": sid,
        "service": service,
        "request": request,
        "location": location,
        "url": walker.page.url,
        "html": walker.page.html,
        "values": walker.values,
        "cookies": walker.client.export_cookies(),
        "captcha_input": input_name,
        "captcha_image": image_path,
        "button": list(button) if button else None,
    }
    store.save(data)
    return data


def restore(config: Config, sid: str, store: SessionStore | None = None
            ) -> tuple[dict[str, Any], FormWalker]:
    store = store or SessionStore(config)
    data = store.load(sid)
    client = AnyRoRClient(config)
    client.import_cookies(data.get("cookies", []))
    walker = FormWalker(client, Page(data["html"], data["url"]), data.get("values"))
    return data, walker


def _looks_like_reset_form(page: Page) -> bool:
    drp = page.control("drpLandRecord")
    return drp is not None and drp.value in ("", "0")


def submit(config: Config, walker: FormWalker, session: dict[str, Any], answer: str | None,
           *, all_pages: bool = True, max_pages: int = 25,
           store: SessionStore | None = None, save_html: str | None = None
           ) -> dict[str, Any]:
    """Post the form (with captcha answer) and parse the result page."""
    store = store or SessionStore(config)
    data = walker.form_data()
    if session.get("captcha_input"):
        if not answer:
            raise InvalidInput("A captcha answer is required.")
        data[session["captcha_input"]] = answer.strip()
    if session.get("button"):
        name, value = session["button"]
        data[name] = value
    page = walker.client.post(walker.page.action_url, data, submit=True)
    walker.page = page

    if page.captcha_rejected():
        cap = page.captcha()
        if cap is not None:
            # The portal keeps the selections in ViewState and serves a new
            # captcha, so the same session can be retried.
            new = save_session(config, walker, session["service"], session["request"],
                               session.get("location", {}), store, sid=session["id"])
            raise CaptchaRetry(new)
        store.delete(session["id"])
        raise CaptchaRejected("The portal rejected the captcha answer.",
                              hint="Run the same 'anyror fetch' again for a new captcha.")

    target = page.redirect_target()
    if target and target.split("?")[0] != page.url.split("?")[0]:
        page = walker.client.get(target, referer=page.url)
        walker.page = page

    no_rec = page.no_record_message()
    result = parse_result(page)
    if no_rec and not any(t["row_count"] for t in result["tables"]):
        store.delete(session["id"])
        return {"status": "no_record", "message": no_rec, "data": result}

    other_alerts = [m for m in page.alerts() if m != no_rec]
    if _looks_like_reset_form(page) and not result["tables"]:
        store.delete(session["id"])
        if other_alerts:
            raise PortalError(other_alerts[0], details={"messages": other_alerts})
        raise SessionExpired("The portal returned an empty form; the session has "
                             "probably expired.",
                             hint="Run the same 'anyror fetch' again.")

    if all_pages and page.is_webforms:
        extra, seen = [], {"Page$1"}
        queue = list(page.pager_targets())
        while queue and len(seen) < max_pages:
            tgt, arg = queue.pop(0)
            if arg in seen:
                continue
            seen.add(arg)
            nxt = walker.postback(tgt, arg)
            extra.append(parse_result(nxt))
            queue.extend(t for t in nxt.pager_targets() if t[1] not in seen)
        result = merge_pages(result, extra)

    config.ensure_dirs()
    html_path = save_html or str(config.output_dir /
                                 f"{session['service']}-{session['id']}-{int(time.time())}.html")
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(page.html)
    result["html_path"] = html_path
    store.delete(session["id"])
    return {"status": "success", "data": result}


class CaptchaRetry(Exception):
    """The answer was wrong; a new captcha is ready in the same session."""

    def __init__(self, session: dict[str, Any]):
        super().__init__("captcha rejected")
        self.session = session


def describe_controls(controls: list[Control], max_options: int | None = 200
                      ) -> list[dict[str, Any]]:
    return [c.to_dict(max_options) for c in controls]


def session_summary(session: dict[str, Any], ttl: float,
                    inline_captcha: bool = False) -> dict[str, Any]:
    out = {
        "session_id": session["id"],
        "captcha_image": session.get("captcha_image"),
        "expires_in_sec": int(ttl),
    }
    if inline_captcha and session.get("captcha_image"):
        import base64
        with open(session["captcha_image"], "rb") as fh:
            out["captcha_base64"] = base64.b64encode(fh.read()).decode()
    return out


__all__ = [
    "CaptchaRetry", "FormWalker", "InputRequired", "Prepared", "describe_controls", "form_prepare", "restore", "rural_prepare",
    "save_session", "session_summary", "submit", "walk_location",
]
