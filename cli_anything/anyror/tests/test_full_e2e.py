"""End-to-end tests: the real CLI, as a subprocess, against the fake portal.

See TEST.md for why the backend is a local fake (AnyRoR only serves Indian
IPs). ``test_live.py`` covers the real portal when ANYROR_LIVE=1.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cli_anything.anyror.tests import fake_portal


def _resolve_cli(name: str) -> list[str]:
    """Installed command if present, else ``python -m`` (for dev checkouts).

    Set CLI_ANYTHING_FORCE_INSTALLED=1 to require the installed command.
    """
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    return [sys.executable, "-m", "cli_anything.anyror"]


CLI = _resolve_cli("anyror")


@pytest.fixture(scope="module")
def portal():
    server, state, url = fake_portal.start()
    yield state, url
    server.shutdown()


@pytest.fixture
def run(portal, tmp_path):
    _, url = portal
    env = {**os.environ, "ANYROR_BASE_URL": url, "ANYROR_HOME": str(tmp_path / "home"),
           "ANYROR_MIN_INTERVAL": "0", "NO_PROXY": "127.0.0.1,localhost",
           "no_proxy": "127.0.0.1,localhost"}
    env.pop("ANYROR_CAPTCHA_CMD", None)
    env.pop("ANYROR_PROXY", None)

    def _run(*args: str, check: bool = True) -> tuple[int, dict]:
        proc = subprocess.run(CLI + ["--json", *args], capture_output=True, text=True,
                              env=env, timeout=60)
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            raise AssertionError(f"not JSON (exit {proc.returncode}): {proc.stdout!r} "
                                 f"{proc.stderr[-2000:]!r}")
        if check:
            assert proc.returncode == 0, data
        return proc.returncode, data

    _run.home = tmp_path / "home"  # type: ignore[attr-defined]
    return _run


LOC = ["-d", "Bhavnagar", "-t", "Sihor", "-v", "Sihor"]


# ------------------------------------------------------------------ offline
def test_help():
    proc = subprocess.run(CLI + ["--help"], capture_output=True, text=True)
    assert proc.returncode == 0 and "fetch" in proc.stdout


def test_services_and_districts(run):
    _, data = run("services")
    assert data["count"] >= 16
    assert {"vf7", "vf8a", "vf6", "entry-list", "integrated"} <= {
        s["id"] for s in data["services"]}
    _, d = run("service", "712")
    assert d["service"]["id"] == "vf7" and "--survey" in d["service"]["example"]
    _, dist = run("districts")
    assert dist["count"] == 34


# ------------------------------------------------------------------ 7/12 flow
def test_vf7_agent_flow_with_wrong_then_right_captcha(run):
    _, first = run("fetch", "vf7", *LOC, "--survey", "221 paiki 1")
    assert first["status"] == "captcha_required"
    assert first["location"]["village"]["code"] == "029"
    img = Path(first["captcha_image"])
    assert img.exists() and img.read_bytes().startswith(b"\x89PNG")
    sid = first["session_id"]
    assert first["next"].endswith(f"submit {sid} --captcha <TEXT>")

    _, retry = run("submit", sid, "--captcha", "WRONG", "--inline-captcha")
    assert retry["status"] == "captcha_required" and retry["captcha_rejected"]
    assert retry["session_id"] == sid and retry["captcha_base64"]

    _, res = run("submit", sid, "--captcha", "xy34z")
    assert res["ok"] and res["status"] == "success"
    data = res["data"]
    assert data["fields"]["survey_no"] == "221/p૧"
    owners = data["tables"][0]["rows"]
    assert owners[0]["ખાતેદારનું નામ"] == "પટેલ રમેશભાઈ કાનજીભાઈ"
    assert Path(data["html_path"]).exists()
    # The session is consumed.
    code, gone = run("submit", sid, "--captcha", "x", check=False)
    assert code == 1 and gone["error"]["code"] == "not_found"


def test_integrated_follows_redirect(run):
    _, first = run("fetch", "integrated", "-d", "14", "-t", "03", "-v", "040",
                   "--survey", "48p4")
    _, res = run("submit", first["session_id"], "--captcha", "AB12C")
    assert res["data"]["url"].endswith("Information_pages/InfoSurveyNoDetail.aspx")
    assert res["data"]["fields"]["survey"] == "48/p૪"
    assert "PDFView1.aspx" in res["data"]["links"][0]["url"]


def test_entry_list_pagination(run):
    _, first = run("fetch", "entry-list", "-d", "Bhavnagar", "-t", "Sihor", "-v", "Agiyali",
                   "--year", "2024", "--month", "March")
    _, res = run("submit", first["session_id"], "--captcha", "AB12C")
    assert res["data"]["pages"] == 2
    entries = res["data"]["tables"][0]["rows"]
    assert [e["નોંધ નંબર"] for e in entries] == ["101", "102", "103"]

    _, first = run("fetch", "entry-list", *LOC, "--year", "૨૦૨૪", "--month", "3")
    _, one = run("submit", first["session_id"], "--captcha", "AB12C", "--first-page-only")
    assert one["data"]["tables"][0]["row_count"] == 2


def test_no_record(run):
    _, first = run("fetch", "vf8a", *LOC, "--khata", "999")
    _, res = run("submit", first["session_id"], "--captcha", "AB12C")
    assert res["status"] == "no_record" and res["ok"]
    assert "No Record" in res["message"]


def test_input_required_lists_options(run):
    _, res = run("fetch", "vf7", *LOC)
    assert res["status"] == "input_required"
    ctl = res["controls"][0]
    assert ctl["id"] == "ddlSurveyNo" and ctl["option_count"] == 4


def test_field_override(run):
    _, first = run("fetch", "vf6", *LOC, "--field", "txtNoteNo=5123")
    _, res = run("submit", first["session_id"], "--captcha", "AB12C")
    assert res["data"]["fields"]["note_no"] == "5123"


def test_text_inputs_mapped_from_params(run):
    for service, flag, value, key in [
        ("vf8a", "--khata", "1043", "khata_no"),
        ("notice-135d", "--entry", "77", "note_no"),
        ("old-to-new-survey", "--old-survey", "12", "old_survey_no"),
        ("khata-by-owner", "--owner", "પટેલ", "owner_name"),
    ]:
        _, first = run("fetch", service, *LOC, flag, value)
        assert first["status"] == "captcha_required", (service, first)
        _, res = run("submit", first["session_id"], "--captcha", "AB12C")
        assert res["data"]["fields"][key] == value, service


def test_unknown_survey_is_not_found(run):
    code, res = run("fetch", "vf7", *LOC, "--survey", "9999", check=False)
    assert code == 1 and res["error"]["code"] == "not_found"
    assert "221" in res["error"]["details"]["sample_options"]


# ------------------------------------------------------------------ discovery
def test_options_search(run):
    _, res = run("options", "vf7", *LOC, "--search", "221")
    texts = [o["text"] for o in res["controls"][0]["options"]]
    assert texts == ["221", "221/p૧"]


def test_talukas_villages_and_cache(run, portal):
    state, _ = portal
    _, t = run("talukas", "-d", "Bhavnagar")
    assert {x["name_latin"] for x in t["talukas"]} == {"sihor", "palitana"}
    assert t["cached"] is False
    before = state.requests
    _, t2 = run("talukas", "-d", "ભાવનગર")
    assert t2["cached"] is True and state.requests == before
    _, v = run("villages", "-d", "14", "-t", "Sihor", "--search", "akri")
    assert [x["code"] for x in v["villages"]] == ["040"]


# ------------------------------------------------------------------ errors
def test_unknown_village(run):
    code, res = run("fetch", "vf7", "-d", "Bhavnagar", "-t", "Sihor", "-v", "Mumbai",
                    "--survey", "1", check=False)
    assert code == 1 and res["status"] == "error"
    assert res["error"]["code"] == "not_found" and "anyror villages" in res["error"]["hint"]


def test_waf_block_is_reported_not_retried(run, portal):
    state, _ = portal
    state.waf = True
    try:
        before = state.requests
        code, res = run("fetch", "vf7", *LOC, "--survey", "221", check=False)
        assert code == 1 and res["error"]["code"] == "waf_blocked"
        assert res["error"]["retryable"] is False
        assert state.requests - before == 1
    finally:
        state.waf = False


def test_unreachable_portal(tmp_path):
    env = {**os.environ, "ANYROR_BASE_URL": "http://127.0.0.1:9/",
           "ANYROR_HOME": str(tmp_path), "ANYROR_MIN_INTERVAL": "0",
           "NO_PROXY": "127.0.0.1"}
    proc = subprocess.run(CLI + ["--json", "doctor"], capture_output=True, text=True,
                          env=env, timeout=60)
    data = json.loads(proc.stdout)
    assert data["checks"]["portal"]["reachable"] is False


# ------------------------------------------------------------------ captcha cmd
def test_captcha_command_mode_single_call(run):
    solver = f"{sys.executable} -c \"print('AB12C')\""
    _, res = run("fetch", "vf7", *LOC, "--survey", "221", "--captcha-cmd", solver)
    assert res["status"] == "success"
    assert res["data"]["fields"]["survey_no"] == "221"


# ------------------------------------------------------------------ generic forms
def test_form_inspect_and_fetch(run):
    _, ins = run("form", "inspect", "--page", "rural", "--set", "drpLandRecord=2",
                 "--set", "ddlDistrict=Bhavnagar")
    assert [s["control"] for s in ins["steps"]] == ["drpLandRecord", "ddlDistrict"]
    tal = next(c for c in ins["controls"] if c["id"] == "ddlTaluka")
    assert tal["option_count"] == 2 and not ins["has_captcha"]

    _, first = run("form", "fetch", "--page", "rural", "--set", "drpLandRecord=1",
                   "--set", "ddlDistrict=14", "--set", "ddlTaluka=03",
                   "--set", "ddlVillage=029", "--set", "ddlSurveyNo=221")
    assert first["status"] == "captcha_required"
    _, res = run("submit", first["session_id"], "--captcha", "AB12C")
    assert res["data"]["fields"]["survey_no"] == "221"


# ------------------------------------------------------------------ sessions
def test_sessions_list_and_rm(run):
    _, first = run("fetch", "vf7", *LOC, "--survey", "221")
    _, lst = run("sessions", "list")
    assert first["session_id"] in [s["session_id"] for s in lst["sessions"]]
    _, again = run("captcha", first["session_id"])
    assert again["captcha_image"] == first["captcha_image"]
    _, rm = run("sessions", "rm", first["session_id"])
    assert rm["removed"] is True


def test_captcha_command_retries_after_wrong_answer(run, tmp_path):
    solver = tmp_path / "solver.py"
    solver.write_text(
        "import os, sys\n"
        f"st = {str(tmp_path / 'n')!r}\n"
        "n = int(open(st).read()) if os.path.exists(st) else 0\n"
        "open(st, 'w').write(str(n + 1))\n"
        "print(['NOPE', 'XY34Z'][min(n, 1)])\n")
    _, res = run("fetch", "vf7", *LOC, "--survey", "221",
                 "--captcha-cmd", f"{sys.executable} {solver} {{image}}")
    assert res["status"] == "success"
    assert (tmp_path / "n").read_text() == "2"
