"""Tests against the real AnyRoR portal. Opt-in: ANYROR_LIVE=1.

Needs an Indian IP (or ANYROR_PROXY). They make only a handful of requests
and never submit a captcha, so they cannot trip the firewall's rate limits.
"""

from __future__ import annotations

import os

import pytest

from cli_anything.anyror.core.client import AnyRoRClient
from cli_anything.anyror.core.config import Config
from cli_anything.anyror.core.locations import DISTRICTS
from cli_anything.anyror.core.services import SERVICES, option_matches

pytestmark = pytest.mark.skipif(os.environ.get("ANYROR_LIVE") != "1",
                                reason="set ANYROR_LIVE=1 to test the real portal")


@pytest.fixture(scope="module")
def landing():
    cfg = Config(ignore_maintenance=False)
    return AnyRoRClient(cfg).get(cfg.rural_url)


def test_service_catalogue_matches_portal(landing):
    drp = landing.control("drpLandRecord")
    live = {o.value: o.text for o in drp.real_options}
    for s in SERVICES:
        if s.code:
            assert s.code in live, f"{s.id}: code {s.code} gone"
            assert option_matches(s, live[s.code]), f"{s.id}: text now {live[s.code]!r}"


def test_district_list_matches_portal(landing):
    live = {o.value for o in landing.control("ddlDistrict").real_options}
    assert {d.code for d in DISTRICTS} <= live


def test_captcha_present(landing):
    assert landing.captcha() is not None
