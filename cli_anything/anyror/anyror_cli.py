"""anyror — agent-native CLI for AnyRoR, Gujarat's land record portal.

AnyRoR (https://anyror.gujarat.gov.in/) publishes Gujarat's land records:
VF-7/12, VF-8A khata, VF-6 mutation entries, 135-D notices, entry lists,
revenue cases, owner search and more. This CLI drives the portal's forms
over plain HTTP and returns structured JSON, so AI models can look up land
records for the people they help.

Every lookup ends with a captcha, so lookups are two-step for agents:

    anyror --json fetch vf7 --district Bhavnagar --taluka Sihor \\
        --village Sihor --survey 221
    # -> {"status": "captcha_required", "session_id": "3fa2c1d0",
    #     "captcha_image": "/home/me/.anyror-cli/sessions/3fa2c1d0.captcha...png"}
    anyror --json submit 3fa2c1d0 --captcha 7KX2P
    # -> {"status": "success", "data": {"fields": ..., "tables": ..., "text": ...}}

Run without arguments for an interactive REPL.
"""

from __future__ import annotations

import functools
import json
import shlex
import sys
from typing import Any, Callable

import click

from cli_anything.anyror import __version__
from cli_anything.anyror.core import captcha as captcha_mod
from cli_anything.anyror.core import directory
from cli_anything.anyror.core.client import AnyRoRClient, describe_proxy, in_maintenance_window
from cli_anything.anyror.core.config import Config
from cli_anything.anyror.core.engine import (CaptchaRetry, InputRequired, describe_controls,
                                             form_prepare, restore, rural_prepare,
                                             save_session, session_summary, submit)
from cli_anything.anyror.core.errors import AnyRoRError, InvalidInput, NotFound
from cli_anything.anyror.core.locations import DISTRICTS
from cli_anything.anyror.core.services import SERVICES, get_service
from cli_anything.anyror.core.sessions import SessionStore
from cli_anything.anyror.core.text import name_score, survey_key, transliterate

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"], "max_content_width": 100}


class State:
    def __init__(self) -> None:
        self.json = False
        self.config = Config()


pass_state = click.make_pass_decorator(State, ensure=True)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _emit(state: State, payload: dict[str, Any]) -> None:
    if state.json:
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return
    _pretty(payload)


def _pretty(p: dict[str, Any]) -> None:
    status = p.get("status")
    if status == "error":
        e = p["error"]
        click.secho(f"✗ {e['message']}  [{e['code']}]", fg="red", err=True)
        if e.get("hint"):
            click.echo(f"  hint: {e['hint']}", err=True)
        details = e.get("details") or {}
        for key in ("candidates", "closest"):
            for c in details.get(key, []):
                click.echo(f"    {c['code']:>6}  {c['name']}", err=True)
        if details.get("sample_options"):
            click.echo("  options: " + ", ".join(details["sample_options"][:30]), err=True)
        return
    if status == "captcha_required":
        if p.get("captcha_rejected"):
            click.secho("✗ The previous captcha answer was wrong; here is a new one.",
                        fg="yellow")
        click.secho("● Captcha required", fg="cyan")
        click.echo(f"  image:   {p.get('captcha_image')}")
        click.echo(f"  then:    {p.get('next')}")
        return
    if status == "input_required":
        click.secho(f"● {p['message']}", fg="yellow")
        click.echo(f"  hint: {p['hint']}")
        for c in p.get("controls", []):
            click.echo(f"  {c['id']}  ({c['kind']}){'  ' + c['label'] if c.get('label') else ''}")
            opts = c.get("options") or []
            for o in opts[:25]:
                click.echo(f"      {o['value']:>12}  {o['text']}")
            if len(opts) > 25 or c.get("options_truncated"):
                click.echo(f"      ... {c.get('option_count')} options in total (use --json)")
        return
    if status == "no_record":
        click.secho(f"● No record: {p.get('message')}", fg="yellow")
        return
    if status == "success" and "data" in p and isinstance(p["data"], dict) \
            and "text" in p["data"]:
        _print_record(p)
        return
    _print_generic(p)


def _print_record(p: dict[str, Any]) -> None:
    loc = p.get("location") or {}
    parts = [loc[k]["name"] for k in ("district", "taluka", "village") if k in loc]
    if parts:
        click.secho(" / ".join(parts), bold=True)
    data = p["data"]
    if data.get("fields"):
        width = max(len(k) for k in data["fields"])
        for k, v in data["fields"].items():
            click.echo(f"{k:<{width}}  {v}")
    for t in data.get("tables", []):
        click.echo()
        headers = t.get("headers")
        if headers:
            click.secho(" | ".join(headers), bold=True)
        for row in t["rows"]:
            cells = row.get("cells") if "cells" in row else list(row.values())
            click.echo(" | ".join(str(c).replace("\n", " / ") for c in cells))
    if not data.get("fields") and not data.get("tables"):
        click.echo(data.get("text", ""))
    for link in data.get("links", []):
        click.echo(f"link: {link['text']}  {link['url']}")
    if data.get("html_path"):
        click.secho(f"\nsaved: {data['html_path']}", dim=True)


def _print_generic(p: dict[str, Any], indent: int = 0) -> None:
    pad = "  " * indent
    for k, v in p.items():
        if k in ("ok", "status") and indent == 0:
            continue
        if isinstance(v, dict):
            click.echo(f"{pad}{k}:")
            _print_generic(v, indent + 1)
        elif isinstance(v, list):
            click.echo(f"{pad}{k}: ({len(v)})")
            for item in v[:200]:
                if isinstance(item, dict):
                    click.echo(pad + "  - " + "  ".join(f"{a}={b}" for a, b in item.items()
                                                        if not isinstance(b, (list, dict))))
                else:
                    click.echo(f"{pad}  - {item}")
        else:
            click.echo(f"{pad}{k}: {v}")


def _ok(**kw: Any) -> dict[str, Any]:
    return {"ok": True, "status": "success", **kw}


def handle(fn: Callable) -> Callable:
    """Run a command and turn every outcome into one JSON envelope."""

    @functools.wraps(fn)
    @pass_state
    def wrapper(state: State, *args: Any, **kwargs: Any) -> None:
        try:
            payload = fn(state, *args, **kwargs)
        except InputRequired as ir:
            payload = {"ok": False, "status": "input_required", "message": ir.message,
                       "hint": ir.hint, "controls": describe_controls(ir.controls)}
            if ir.unused:
                payload["unused_inputs"] = ir.unused
        except AnyRoRError as exc:
            _emit(state, {"ok": False, "status": "error", "error": exc.to_dict()})
            sys.exit(1)
        if payload is not None:
            _emit(state, payload)

    return wrapper


def _parse_kv(items: tuple[str, ...], opt: str) -> list[tuple[str, str]]:
    out = []
    for item in items:
        if "=" not in item:
            raise InvalidInput(f"{opt} expects NAME=VALUE, got '{item}'.")
        k, v = item.split("=", 1)
        out.append((k.strip(), v.strip()))
    return out


# ---------------------------------------------------------------------------
# Root
# ---------------------------------------------------------------------------

@click.group(context_settings=CONTEXT_SETTINGS, invoke_without_command=True)
@click.option("--json", "json_output", is_flag=True,
              help="Machine-readable JSON output (recommended for AI agents).")
@click.option("--proxy", envvar="ANYROR_PROXY", default=None, metavar="URL",
              help="HTTP(S) proxy for portal traffic. AnyRoR only serves Indian IPs. "
                   "[env: ANYROR_PROXY]")
@click.option("--home", envvar="ANYROR_HOME", default=None, metavar="DIR",
              help="State directory (sessions, cache, saved pages). Default ~/.anyror-cli")
@click.option("--min-interval", type=float, default=None, metavar="SEC",
              help="Minimum seconds between portal requests (default 2). "
                   "[env: ANYROR_MIN_INTERVAL]")
@click.option("--ignore-maintenance", is_flag=True,
              help="Do not refuse to run during the 14:00-14:30 IST maintenance window.")
@click.version_option(__version__, prog_name="anyror")
@click.pass_context
def cli(ctx: click.Context, json_output: bool, proxy: str | None, home: str | None,
        min_interval: float | None, ignore_maintenance: bool) -> None:
    """Agent-native CLI for AnyRoR (Gujarat land records).

    \b
    Start here:
      anyror services                 what the portal offers
      anyror districts                district names and codes
      anyror talukas  --district X    talukas of a district
      anyror villages --district X --taluka Y
      anyror options  SERVICE --district X --taluka Y --village Z
      anyror fetch    SERVICE --district X --taluka Y --village Z [--survey N ...]
      anyror submit   SESSION_ID --captcha TEXT
    """
    state = ctx.ensure_object(State)
    state.json = state.json or json_output
    cfg = state.config
    if proxy:
        cfg.proxy = proxy
    if home:
        from pathlib import Path
        cfg.home = Path(home).expanduser()
    if min_interval is not None:
        cfg.min_interval = min_interval
    if ignore_maintenance:
        cfg.ignore_maintenance = True
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ---------------------------------------------------------------------------
# Catalogue & locations (offline or cached)
# ---------------------------------------------------------------------------

@cli.command("services")
@click.option("--portal", type=click.Choice(["rural", "urban", "verify", "all"]),
              default="all", show_default=True)
@handle
def services_cmd(state: State, portal: str) -> dict[str, Any]:
    """List every AnyRoR service this CLI can query."""
    items = [s.to_dict() for s in SERVICES if portal in ("all", s.portal)]
    return _ok(services=items, count=len(items))


@cli.command("service")
@click.argument("service_id")
@handle
def service_cmd(state: State, service_id: str) -> dict[str, Any]:
    """Show one service: what it returns and which inputs it needs."""
    s = get_service(service_id)
    d = s.to_dict()
    flags = " ".join(f"--{p.name.replace('_', '-')} VALUE" for p in s.params)
    if s.portal == "rural":
        d["example"] = (f"anyror --json fetch {s.id} --district DISTRICT --taluka TALUKA "
                        f"--village VILLAGE {flags}").strip()
    else:
        d["example"] = f"anyror --json form inspect --page {s.portal}"
    return _ok(service=d)


@cli.command("districts")
@handle
def districts_cmd(state: State) -> dict[str, Any]:
    """List Gujarat's districts with portal codes (offline)."""
    return _ok(districts=[d.to_dict() for d in DISTRICTS], count=len(DISTRICTS))


def _filter(items: list[dict[str, Any]], search: str | None) -> list[dict[str, Any]]:
    if not search:
        return items
    scored = [(max(name_score(search, i["name"]),
                   1.0 if search.lower() in i["name_latin"] else 0.0), i) for i in items]
    return [i for s, i in sorted(scored, key=lambda x: -x[0]) if s >= 0.6]


@cli.command("talukas")
@click.option("--district", "-d", required=True, help="District name (English/Gujarati) or code.")
@click.option("--search", "-s", default=None, help="Filter by (fuzzy) name.")
@click.option("--refresh", is_flag=True, help="Ignore the 30-day cache.")
@handle
def talukas_cmd(state: State, district: str, search: str | None, refresh: bool) -> dict:
    """List talukas of a district (live, cached)."""
    data = directory.talukas(state.config, district, refresh)
    data["talukas"] = _filter(data["talukas"], search)
    data["count"] = len(data["talukas"])
    return _ok(**data)


@cli.command("villages")
@click.option("--district", "-d", required=True)
@click.option("--taluka", "-t", required=True)
@click.option("--search", "-s", default=None, help="Filter by (fuzzy) name.")
@click.option("--refresh", is_flag=True, help="Ignore the 30-day cache.")
@handle
def villages_cmd(state: State, district: str, taluka: str, search: str | None,
                 refresh: bool) -> dict:
    """List villages of a taluka (live, cached)."""
    data = directory.villages(state.config, district, taluka, refresh)
    data["villages"] = _filter(data["villages"], search)
    data["count"] = len(data["villages"])
    return _ok(**data)


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------

def location_options(f: Callable) -> Callable:
    f = click.option("--village", "-v", required=True, help="Village name or code.")(f)
    f = click.option("--taluka", "-t", required=True, help="Taluka name or code.")(f)
    f = click.option("--district", "-d", required=True,
                     help="District name (English/Gujarati) or code.")(f)
    return f


def param_options(f: Callable) -> Callable:
    for name, help_ in reversed([
        ("survey", "Survey / block number (221, 221/1, 221/p1, 221 paiki 1)."),
        ("old-survey", "Old survey number (old-to-new-survey)."),
        ("khata", "Khata (account) number."),
        ("entry", "Entry / nondh / mutation number."),
        ("year", "Year (entry-list)."),
        ("month", "Month 1-12 or name (entry-list)."),
        ("owner", "Owner name (khata-by-owner)."),
        ("case", "Case number or type (revenue-case)."),
        ("language", "Target language (owner-other-language)."),
    ]):
        f = click.option(f"--{name}", default=None, help=help_)(f)
    f = click.option("--field", "fields", multiple=True, metavar="CONTROL=VALUE",
                     help="Set a form control directly (ids from 'anyror options'). "
                          "Repeatable.")(f)
    return f


def captcha_options(f: Callable) -> Callable:
    f = click.option("--captcha-mode", type=click.Choice(captcha_mod.MODES), default="auto",
                     show_default=True,
                     help="agent: return captcha_required + image and finish with "
                          "'submit'; prompt: ask on the terminal; command: run "
                          "--captcha-cmd.")(f)
    f = click.option("--captcha-cmd", envvar="ANYROR_CAPTCHA_CMD", default=None,
                     help="Solver command; '{image}' is replaced by the image path.")(f)
    f = click.option("--inline-captcha", is_flag=True,
                     help="Also return the captcha image as base64 in the JSON.")(f)
    f = click.option("--first-page-only", is_flag=True,
                     help="Do not follow result pagination.")(f)
    f = click.option("--max-pages", type=int, default=25, show_default=True)(f)
    f = click.option("--save-html", type=click.Path(dir_okay=False), default=None,
                     help="Where to save the result page HTML.")(f)
    return f


def _collect_params(kw: dict[str, Any]) -> dict[str, str]:
    keys = ("survey", "old_survey", "khata", "entry", "year", "month", "owner", "case",
            "language")
    return {k: str(kw[k]) for k in keys if kw.get(k) not in (None, "")}


def _after_prepare(state: State, walker, service: str, request: dict[str, Any],
                   location: dict[str, Any], unused: dict[str, str],
                   kw: dict[str, Any]) -> dict[str, Any]:
    store = SessionStore(state.config)
    session = save_session(state.config, walker, service, request, location, store)
    mode = captcha_mod.resolve_mode(kw["captcha_mode"], state.json, kw.get("captcha_cmd"))
    if not session.get("captcha_input"):
        return _do_submit(state, session, walker, None, kw, store)
    payload: dict[str, Any] = {}
    for _attempt in range(MAX_SOLVER_ATTEMPTS):
        answer = captcha_mod.solve(mode, session["captcha_image"], kw.get("captcha_cmd"))
        if answer is None:  # agent mode: hand the captcha to the caller
            return _captcha_payload(state, session, kw.get("inline_captcha", False),
                                    rejected=bool(payload), unused=unused)
        payload = _do_submit(state, session, walker, answer, kw, store)
        if payload.get("status") != "captcha_required":
            return payload
        if mode == "prompt":
            click.secho("✗ Wrong captcha; a new one was issued.", fg="yellow", err=True)
        session = store.load(session["id"])
    return payload


# Wrong answers from a person or a solver command before giving up and
# returning captcha_required (the session stays usable with 'submit').
MAX_SOLVER_ATTEMPTS = 3


def _captcha_payload(state: State, session: dict[str, Any], inline: bool,
                     rejected: bool = False, unused: dict[str, str] | None = None
                     ) -> dict[str, Any]:
    p: dict[str, Any] = {
        "ok": False,
        "status": "captcha_required",
        "service": session["service"],
        "location": session.get("location"),
        **session_summary(session, state.config.session_ttl, inline),
        "message": "Read the characters in the captcha image (or ask the user to), then "
                   "run the 'next' command with that text.",
        "next": f"anyror --json submit {session['id']} --captcha <TEXT>",
    }
    if rejected:
        p["captcha_rejected"] = True
    if unused:
        p["unused_inputs"] = unused
    return p


def _do_submit(state: State, session: dict[str, Any], walker, answer: str | None,
               kw: dict[str, Any], store: SessionStore) -> dict[str, Any]:
    try:
        res = submit(state.config, walker, session, answer,
                     all_pages=not kw.get("first_page_only", False),
                     max_pages=kw.get("max_pages", 25), store=store,
                     save_html=kw.get("save_html"))
    except CaptchaRetry as retry:
        return _captcha_payload(state, retry.session, kw.get("inline_captcha", False),
                                rejected=True)
    out = {"ok": res["status"] in ("success", "no_record"), "status": res["status"],
           "service": session["service"], "location": session.get("location"),
           "query": session.get("request")}
    if res.get("message"):
        out["message"] = res["message"]
    out["data"] = res.get("data")
    return out


@cli.command("fetch")
@click.argument("service_id", metavar="SERVICE")
@location_options
@param_options
@captcha_options
@handle
def fetch_cmd(state: State, service_id: str, district: str, taluka: str, village: str,
              fields: tuple[str, ...], **kw: Any) -> dict[str, Any]:
    """Look up a rural land record. SERVICE is an id from 'anyror services'.

    \b
    Examples:
      anyror fetch vf7          -d Bhavnagar -t Sihor -v Sihor --survey 221
      anyror fetch vf8a         -d 14 -t 03 -v 029 --khata 1043
      anyror fetch vf6          -d Anand -t Borsad -v Davol --entry 5123
      anyror fetch entry-list   -d Anand -t Borsad -v Davol --year 2024 --month 3
      anyror fetch khata-by-owner -d Rajkot -t Gondal -v Moviya --owner "પટેલ"
      anyror fetch integrated   -d Surat -t Olpad -v Sayan --survey 45/p1
    """
    params = _collect_params(kw)
    prep = rural_prepare(state.config, service_id, district, taluka, village, params,
                         dict(_parse_kv(fields, "--field")))
    return _after_prepare(state, prep.walker, prep.service, prep.request, prep.location,
                          prep.unused, kw)


@cli.command("options")
@click.argument("service_id", metavar="SERVICE")
@location_options
@param_options
@click.option("--control", "-c", default=None, help="Only this control (e.g. ddlSurveyNo).")
@click.option("--search", "-s", default=None,
              help="Filter options (survey numbers match exactly-normalised, names fuzzily).")
@handle
def options_cmd(state: State, service_id: str, district: str, taluka: str, village: str,
                fields: tuple[str, ...], control: str | None, search: str | None,
                **kw: Any) -> dict[str, Any]:
    """List the inputs a service asks for at a village, with all valid options.

    Use it to find exact survey numbers, khata numbers, years etc. before
    'fetch'. No captcha is involved.
    """
    params = _collect_params(kw)
    prep = rural_prepare(state.config, service_id, district, taluka, village, params,
                         dict(_parse_kv(fields, "--field")), discover_only=True)
    ctls = describe_controls(prep.request.pop("discovered"), max_options=None)
    if control:
        ctls = [c for c in ctls if c["id"].lower() == control.lower()
                or c["name"].lower() == control.lower()]
        if not ctls:
            raise NotFound(f"No control '{control}' for this service.")
    if search:
        key = survey_key(search)
        for c in ctls:
            if "options" in c:
                c["options"] = [o for o in c["options"]
                                if survey_key(o["text"]).startswith(key)
                                or name_score(search, o["text"]) >= 0.8
                                or search.lower() in transliterate(o["text"])]
                c["option_count"] = len(c["options"])
    return _ok(service=prep.service, location=prep.location, controls=ctls,
               unused_inputs=prep.unused or None)


@cli.command("submit")
@click.argument("session_id")
@click.option("--captcha", "answer", required=True, help="The captcha text.")
@click.option("--inline-captcha", is_flag=True,
              help="Return a new captcha as base64 if the answer is rejected.")
@click.option("--first-page-only", is_flag=True)
@click.option("--max-pages", type=int, default=25, show_default=True)
@click.option("--save-html", type=click.Path(dir_okay=False), default=None)
@handle
def submit_cmd(state: State, session_id: str, answer: str, **kw: Any) -> dict[str, Any]:
    """Finish a lookup that returned captcha_required."""
    store = SessionStore(state.config)
    session, walker = restore(state.config, session_id, store)
    return _do_submit(state, session, walker, answer, kw, store)


@cli.command("captcha")
@click.argument("session_id")
@click.option("--inline", is_flag=True, help="Include the image as base64.")
@handle
def captcha_cmd(state: State, session_id: str, inline: bool) -> dict[str, Any]:
    """Show the captcha of a pending session again."""
    session = SessionStore(state.config).load(session_id)
    return _captcha_payload(state, session, inline)


# ---------------------------------------------------------------------------
# Generic forms (urban property card, RoR verification, anything else)
# ---------------------------------------------------------------------------

def _page_url(cfg: Config, page: str) -> str:
    return {"rural": cfg.rural_url, "urban": cfg.urban_page_url,
            "verify": cfg.verify_url}.get(page, cfg.url(page))


@cli.group("form")
def form_grp() -> None:
    """Drive any AnyRoR form step by step (urban property card, RoR verify, ...).

    \b
    1. anyror form inspect --page urban
    2. anyror form inspect --page urban --set ddlDistrict=Surat
       (repeat, adding one --set per step; dropdowns post back like the website)
    3. anyror form fetch   --page urban --set ... --set ...   (captcha + result)
    """


@form_grp.command("inspect")
@click.option("--page", "page", default="urban", show_default=True,
              help="rural | urban | verify | a path on the portal.")
@click.option("--set", "sets", multiple=True, metavar="CONTROL=VALUE")
@click.option("--all-options", is_flag=True, help="Do not truncate option lists.")
@handle
def form_inspect(state: State, page: str, sets: tuple[str, ...], all_options: bool) -> dict:
    """Open a form, apply --set steps, and list its controls."""
    walker = form_prepare(state.config, _page_url(state.config, page),
                          _parse_kv(sets, "--set"))
    pg = walker.page
    cap = pg.captcha()
    return _ok(url=pg.url, title=pg.soup.title.get_text(strip=True) if pg.soup.title else "",
               steps=walker.trail,
               controls=describe_controls(pg.controls(), None if all_options else 100),
               buttons=[{"name": n, "value": v} for n, v in pg.buttons()],
               has_captcha=cap is not None, messages=pg.alerts() or None)


@form_grp.command("fetch")
@click.option("--page", "page", default="urban", show_default=True)
@click.option("--set", "sets", multiple=True, metavar="CONTROL=VALUE")
@captcha_options
@handle
def form_fetch(state: State, page: str, sets: tuple[str, ...], **kw: Any) -> dict:
    """Fill a form with --set steps, then solve the captcha and submit."""
    steps = _parse_kv(sets, "--set")
    walker = form_prepare(state.config, _page_url(state.config, page), steps)
    request = {"page": page, "set": dict(steps)}
    location = {"steps": walker.trail}
    return _after_prepare(state, walker, f"form:{page}", request, location, {}, kw)


# ---------------------------------------------------------------------------
# Sessions & diagnostics
# ---------------------------------------------------------------------------

@cli.group("sessions")
def sessions_grp() -> None:
    """Pending captcha sessions."""


@sessions_grp.command("list")
@handle
def sessions_list(state: State) -> dict:
    items = SessionStore(state.config).list()
    return _ok(sessions=items, count=len(items))


@sessions_grp.command("rm")
@click.argument("session_id")
@handle
def sessions_rm(state: State, session_id: str) -> dict:
    return _ok(removed=SessionStore(state.config).delete(session_id))


@sessions_grp.command("prune")
@handle
def sessions_prune(state: State) -> dict:
    return _ok(removed=SessionStore(state.config).prune())


@cli.command("doctor")
@click.option("--offline", is_flag=True, help="Skip the network check.")
@handle
def doctor_cmd(state: State, offline: bool) -> dict:
    """Check configuration and whether the portal is reachable from here."""
    cfg = state.config
    checks: dict[str, Any] = {
        "version": __version__,
        "base_url": cfg.base_url,
        "proxy": describe_proxy(cfg.proxy),
        "home": str(cfg.home),
        "maintenance_window_now": in_maintenance_window(),
        "captcha_cmd_configured": bool(captcha_mod.os.environ.get("ANYROR_CAPTCHA_CMD")),
    }
    if not offline:
        try:
            page = AnyRoRClient(cfg).get(cfg.rural_url)
            drp = page.control("drpLandRecord")
            dist = page.control("ddlDistrict")
            checks["portal"] = {
                "reachable": True,
                "services_listed": len(drp.real_options) if drp else 0,
                "districts_listed": len(dist.real_options) if dist else 0,
                "has_captcha": page.captcha() is not None,
            }
        except AnyRoRError as exc:
            checks["portal"] = {"reachable": False, **exc.to_dict()}
    ok = offline or checks.get("portal", {}).get("reachable", False)
    return {"ok": ok, "status": "success" if ok else "degraded", "checks": checks}


# ---------------------------------------------------------------------------
# REPL
# ---------------------------------------------------------------------------

@cli.command("repl")
@pass_state
def repl(state: State) -> None:
    """Interactive shell (the default when no command is given)."""
    from cli_anything.anyror.utils.repl_skin import ReplSkin

    skin = ReplSkin("anyror", version=__version__)
    skin.print_banner()
    skin.info("Type a command without the 'anyror' prefix, e.g. "
              "'fetch vf7 -d Bhavnagar -t Sihor -v Sihor --survey 221'. "
              "'help' lists commands, 'json' toggles JSON output, 'exit' quits.")
    pt = skin.create_prompt_session()
    while True:
        try:
            line = skin.get_input(pt, project_name="json" if state.json else "")
        except (EOFError, KeyboardInterrupt):
            break
        line = (line or "").strip()
        if not line:
            continue
        if line in ("exit", "quit", "q"):
            break
        if line == "json":
            state.json = not state.json
            skin.info(f"JSON output {'on' if state.json else 'off'}")
            continue
        if line == "help":
            skin.help({name: (cmd.get_short_help_str(70) or "")
                       for name, cmd in sorted(cli.commands.items()) if name != "repl"})
            continue
        try:
            args = shlex.split(line)
        except ValueError as exc:
            skin.error(str(exc))
            continue
        if args and args[0] == "anyror":
            args = args[1:]
        try:
            cli.main(args=args, prog_name="anyror", standalone_mode=False, obj=state)
        except click.exceptions.UsageError as exc:
            skin.error(exc.format_message())
        except click.exceptions.Abort:
            skin.warning("aborted")
        except SystemExit:
            pass
    skin.print_goodbye()


def main() -> None:
    cli(obj=State())


if __name__ == "__main__":
    main()
