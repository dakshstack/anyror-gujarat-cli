"""Unit tests for anyror-cli core modules (no network)."""

from __future__ import annotations

import base64
import datetime as dt
import sys
import time

import pytest
import requests

from cli_anything.anyror.core import captcha as captcha_mod
from cli_anything.anyror.core.client import IST, _classify_connection_error, in_maintenance_window
from cli_anything.anyror.core.config import Config
from cli_anything.anyror.core.engine import choose_option, month_number
from cli_anything.anyror.core.errors import (Ambiguous, InvalidInput, NotFound,
                                             SessionExpired)
from cli_anything.anyror.core.locations import resolve_district, resolve_option
from cli_anything.anyror.core.results import parse_result
from cli_anything.anyror.core.services import SERVICES, get_service, option_matches
from cli_anything.anyror.core.sessions import SessionStore
from cli_anything.anyror.core.text import (name_key, name_score, survey_key,
                                           to_ascii_digits, to_gujarati_digits,
                                           transliterate)
from cli_anything.anyror.core.webforms import Page, is_waf_block
from cli_anything.anyror.tests import fake_portal


@pytest.fixture
def cfg(tmp_path):
    return Config(base_url="http://127.0.0.1:1/", home=tmp_path, min_interval=0)


# ------------------------------------------------------------------ text
class TestText:
    def test_digits_roundtrip(self):
        assert to_ascii_digits("૨૨૧/પ૧") == "221/પ1"
        assert to_gujarati_digits("2024") == "૨૦૨૪"

    @pytest.mark.parametrize("gu,latin", [
        ("ભાવનગર", "bhavanagar"), ("સિહોર", "sihor"), ("રાજકોટ", "rajakot"),
    ])
    def test_transliterate(self, gu, latin):
        assert transliterate(gu) == latin

    @pytest.mark.parametrize("a,b", [
        ("Lakhpat", "લખપત"), ("Lkhpt", "Lakhpat"), ("Bhavnagar", "ભાવનગર"),
        ("Sihor", "સિહોર - 029"), ("Agiyali", "અગિયાળી"),
    ])
    def test_name_key_equal(self, a, b):
        assert name_key(a) == name_key(b)

    def test_name_score_orders(self):
        assert name_score("Sihor", "સિહોર") > name_score("Sihor", "પાલીતાણા")
        assert name_score("x", "") == 0.0

    @pytest.mark.parametrize("variant", [
        "221/p1", "221 p 1", "221પૈકી૧", "221/પ૧", "221p૧", "221 paiki 1", "221/P1",
    ])
    def test_survey_key_paiki(self, variant):
        assert survey_key(variant) == "221p1"

    def test_survey_key_keeps_subdivision_slash(self):
        assert survey_key("48/1") != survey_key("481")
        assert survey_key("1300/p1/p2") == "1300p1p2"


# ------------------------------------------------------------------ locations
class TestLocations:
    @pytest.mark.parametrize("q", ["14", "Bhavnagar", "bhavnagar", "ભાવનગર", "Bhavnagr"])
    def test_district_variants(self, q):
        assert resolve_district(q)[0] == "14"

    def test_district_alias(self):
        assert resolve_district("Baroda")[0] == "19"
        assert resolve_district("Kachchh")[0] == "01"

    def test_district_live_option_wins(self):
        assert resolve_district("35", [("35", "નવો જિલ્લો")]) == ("35", "નવો જિલ્લો")

    def test_unknown_district(self):
        with pytest.raises(NotFound):
            resolve_district("Mumbai")

    def test_village_strips_code(self):
        opts = [("029", "સિહોર - 029"), ("040", "અકરી - 040")]
        assert resolve_option("Akri", opts, "village", "x") == ("040", "અકરી - 040")
        assert resolve_option("040", opts, "village", "x")[0] == "040"

    def test_ambiguous(self):
        opts = [("001", "બોડકી - 001"), ("002", "બોડકી - 002")]
        with pytest.raises(Ambiguous) as e:
            resolve_option("Bodki", opts, "village", "x")
        assert len(e.value.details["candidates"]) == 2


# ------------------------------------------------------------------ services
class TestServices:
    def test_unique_ids_and_codes(self):
        ids = [s.id for s in SERVICES]
        codes = [s.code for s in SERVICES if s.code]
        assert len(ids) == len(set(ids))
        assert len(codes) == len(set(codes))

    def test_all_rural_options_covered(self):
        live = {v for v, _ in fake_portal.RECORD_TYPES if v != "0"}
        assert live == {s.code for s in SERVICES if s.portal == "rural"}

    def test_guard_matches_live_text(self):
        texts = dict(fake_portal.RECORD_TYPES)
        for s in SERVICES:
            if s.code:
                assert option_matches(s, texts[s.code]), s.id

    def test_aliases(self):
        assert get_service("712").id == "vf7"
        assert get_service("8A").id == "vf8a"
        assert get_service("VF_6").id == "vf6"
        assert get_service("7").id == "entry-list"

    def test_unknown(self):
        with pytest.raises(NotFound):
            get_service("passport")


# ------------------------------------------------------------------ webforms
def _page_after_village(code="1"):
    portal = fake_portal.Portal()
    P = fake_portal.P
    html = fake_portal.render_form(portal, "s", {
        P + "drpLandRecord": code, P + "ddlDistrict": "14", P + "ddlTaluka": "03",
        P + "ddlVillage": "029"})
    return Page(html, "http://x/LandRecordRural.aspx")


class TestWebforms:
    def test_hidden_fields(self):
        page = _page_after_village()
        h = page.hidden_fields()
        assert h["__VIEWSTATE"] and "__EVENTVALIDATION" in h and h["__EVENTTARGET"] == ""

    def test_controls_and_autopostback(self):
        page = _page_after_village()
        sv = page.control("ddlSurveyNo")
        assert sv.kind == "select" and sv.autopostback
        assert [o.text for o in sv.real_options][:2] == ["221", "221/p૧"]
        assert page.control("drpLandRecord").value == "1"

    def test_hidden_controls_skipped(self):
        page = Page('<form><input type="hidden" name="__VIEWSTATE" value="x"/>'
                    '<div style="display: none"><select name="a"><option>1</option>'
                    '</select></div><select name="b"></select></form>', "http://x/")
        assert [c.name for c in page.controls()] == ["b"]
        assert len(page.controls(include_hidden=True)) == 2

    def test_captcha(self):
        page = _page_after_village()
        cap = page.captcha()
        assert cap.image == fake_portal.PNG
        assert cap.input_name.endswith("txt_captcha_1")

    def test_alerts_and_rejection(self):
        portal = fake_portal.Portal()
        page = Page(fake_portal.render_form(
            portal, "s", {}, alert="Capcha is not matched. કેપ્ચા બરાબર નથી"), "http://x/")
        assert page.captcha_rejected()
        page2 = Page(fake_portal.render_form(portal, "s", {}, alert="No Record Found"),
                     "http://x/")
        assert page2.no_record_message() == "No Record Found"
        assert not page2.captcha_rejected()

    def test_submit_button_skips_cancel(self):
        assert _page_after_village().submit_button()[0].endswith("btnGo")

    def test_pager(self):
        page = Page(fake_portal.entry_grid(1), "http://x/")
        assert page.pager_targets() == [(fake_portal.P + "gvEntry", "Page$2")]

    def test_waf(self):
        assert is_waf_block("<title>Web Page Blocked</title> Attack ID: 1")
        assert not is_waf_block(fake_portal.render_form(fake_portal.Portal(), "s", {}))

    def test_redirect_target(self):
        page = Page("<script>window.open('Information_pages/X.aspx');</script>",
                    "http://h/LandRecordRural.aspx")
        assert page.redirect_target() == "http://h/Information_pages/X.aspx"


class TestChooseOption:
    def test_survey_variants(self):
        ctl = _page_after_village().control("ddlSurveyNo")
        assert choose_option(ctl, "221 paiki 1", "survey").value == "221/p૧"
        assert choose_option(ctl, "48p4", "survey").value == "48/p૪"
        assert choose_option(ctl, "999", "survey") is None

    def test_month_year(self):
        page = _page_after_village("7")
        assert choose_option(page.control("ddlMonth"), "March", "month").value == "3"
        assert choose_option(page.control("ddlMonth"), "૧૧", "month").value == "11"
        assert choose_option(page.control("ddlYear"), "2024", "year").value == "2024"
        assert month_number("sept") == "9"


# ------------------------------------------------------------------ results
class TestResults:
    def test_vf7_result(self):
        portal = fake_portal.Portal()
        P = fake_portal.P
        html = fake_portal.render_form(portal, "s", {
            P + "drpLandRecord": "1", P + "ddlDistrict": "14", P + "ddlTaluka": "03",
            P + "ddlVillage": "029"}, result=fake_portal.vf7_result("221"))
        data = parse_result(Page(html, "http://x/"))
        assert data["fields"]["survey_no"] == "221"
        assert data["fields"]["total_area"].startswith("2-12-34")
        owners = data["tables"][0]
        assert owners["headers"][1] == "ખાતેદારનું નામ"
        assert owners["rows"][1]["ખાતેદારનું નામ"] == "પટેલ સુરેશભાઈ કાનજીભાઈ\n(સંયુક્ત)"
        assert "પટેલ રમેશભાઈ" in data["text"]
        assert "Get Record Detail" not in data["text"]

    def test_pager_rows_dropped(self):
        data = parse_result(Page(fake_portal.entry_grid(1), "http://x/"))
        assert data["tables"][0]["row_count"] == 2

    def test_links(self):
        data = parse_result(Page(fake_portal.integrated_page("1"), "http://h/Information_pages/a"))
        assert data["links"][0]["url"] == "http://h/oldvf712_docs/PDFView1.aspx?detail=abc"
        assert len(data["tables"]) == 2


# ------------------------------------------------------------------ sessions
class TestSessions:
    def test_roundtrip_and_delete(self, cfg):
        store = SessionStore(cfg)
        sid = store.new_id()
        img = store.write_captcha(sid, b"png")
        store.save({"id": sid, "service": "vf7", "captcha_image": img})
        assert store.load(sid)["service"] == "vf7"
        assert store.list()[0]["session_id"] == sid
        assert store.delete(sid)
        with pytest.raises(NotFound):
            store.load(sid)

    def test_expiry(self, cfg):
        cfg.session_ttl = 0.01
        store = SessionStore(cfg)
        store.save({"id": "abcd1234"})
        time.sleep(0.05)
        with pytest.raises(SessionExpired):
            store.load("abcd1234")
        assert store.prune() == 1

    def test_rejects_path_tricks(self, cfg):
        with pytest.raises(NotFound):
            SessionStore(cfg).load("../../etc/passwd")


# ------------------------------------------------------------------ captcha
class TestCaptcha:
    def test_mode_resolution(self, monkeypatch):
        monkeypatch.delenv("ANYROR_CAPTCHA_CMD", raising=False)
        assert captcha_mod.resolve_mode("auto", True, None) == "agent"
        assert captcha_mod.resolve_mode("auto", True, "x") == "command"
        with pytest.raises(InvalidInput):
            captcha_mod.resolve_mode("command", True, None)

    def test_command_solver(self, tmp_path):
        img = tmp_path / "c.png"
        img.write_bytes(b"x")
        cmd = f'{sys.executable} -c "import sys; print(\'noise\'); print(\'AB12C\')" {{image}}'
        assert captcha_mod.solve("command", str(img), cmd) == "AB12C"

    def test_command_failure(self, tmp_path):
        with pytest.raises(InvalidInput):
            captcha_mod.solve("command", "x", f'{sys.executable} -c "import sys; sys.exit(3)"')

    def test_agent_mode_returns_none(self):
        assert captcha_mod.solve("agent", "x") is None


# ------------------------------------------------------------------ client
class TestClient:
    def test_maintenance_window(self):
        assert in_maintenance_window(dt.datetime(2026, 1, 5, 14, 10, tzinfo=IST))
        assert not in_maintenance_window(dt.datetime(2026, 1, 5, 14, 30, tzinfo=IST))
        utc = dt.datetime(2026, 1, 5, 8, 45, tzinfo=dt.timezone.utc)  # 14:15 IST
        assert in_maintenance_window(utc)

    def test_reset_is_geo_block_without_proxy(self, cfg):
        exc = requests.exceptions.ConnectionError("Connection reset by peer")
        assert _classify_connection_error(exc, cfg).code == "geo_blocked"
        cfg.proxy = "http://p:1"
        assert _classify_connection_error(exc, cfg).code == "network_error"


def test_png_fixture_is_png():
    assert fake_portal.PNG.startswith(b"\x89PNG")
    assert base64.b64encode(fake_portal.PNG)


class TestVadodaraTalukas:
    """Names from a real VF-7 page (Sevasi, Vadodara City (West), survey 404)."""

    OPTS = [("1", "વડોદરા શહેર (પૂર્વ)"), ("2", "વડોદરા શહેર (પશ્ચિમ)"),
            ("3", "વડોદરા ગ્રામ્ય"), ("4", "પાદરા")]

    @pytest.mark.parametrize("q,code", [
        ("Vadodara City (West)", "2"), ("Vadodara City West", "2"), ("Vadodara West", "2"),
        ("Vadodara East", "1"), ("Vadodara Rural", "3"), ("Padra", "4"),
        ("વડોદરા શહેર (પશ્ચિમ)", "2"),
    ])
    def test_resolves(self, q, code):
        assert resolve_option(q, self.OPTS, "taluka", "x")[0] == code

    def test_bare_city_name_is_ambiguous(self):
        with pytest.raises(Ambiguous):
            resolve_option("Vadodara", self.OPTS, "taluka", "x")

    def test_village_and_survey(self):
        assert resolve_option("Sevasi", [("1", "સેવાસી"), ("2", "ભાયલી")], "village",
                              "x")[0] == "1"
        assert survey_key("૪૦૪") == survey_key("404")


def test_watermark_removed_from_text():
    html = ("<div id='ContentPlaceHolder1'><p>Village (ગામ)</p>"
            "<p>આ વિગતો માત્ર જાણકારી માટે જ છે</p><p>સેવાસી</p>"
            "<p>જેનો બીજો કોઈ ઉપયોગ કરવો નહી</p></div>")
    assert parse_result(Page(html, "http://x/"))["text"] == "Village (ગામ)\nસેવાસી"


def test_divider_rows_dropped():
    html = ("<table id='t'><tr><th>ખાતા નંબર</th><th>ક્ષેત્રફળ</th></tr>"
            "<tr><td>----------</td><td>------</td></tr>"
            "<tr><td>૯૯૨</td><td>૦-૪૬-૫૪</td></tr></table>")
    rows = parse_result(Page(html, "http://x/"))["tables"][0]["rows"]
    assert rows == [{"ખાતા નંબર": "૯૯૨", "ક્ષેત્રફળ": "૦-૪૬-૫૪"}]
