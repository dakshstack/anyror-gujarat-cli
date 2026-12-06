"""Runtime configuration, read from the environment with CLI overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BASE_URL = "https://anyror.gujarat.gov.in/"

# Paths relative to the base URL.
RURAL_PATH = "LandRecordRural.aspx"
# The urban (e-Milkat / property card) report page. Its form has not been
# captured from the live site, so it is driven by the adaptive form engine.
URBAN_PATH = "emilkat/GeneralReport_IDB.aspx"
VERIFY_PATH = "rorverify.aspx"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def _float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class Config:
    base_url: str = field(
        default_factory=lambda: os.environ.get("ANYROR_BASE_URL", DEFAULT_BASE_URL))
    proxy: str | None = field(
        default_factory=lambda: os.environ.get("ANYROR_PROXY", "").strip() or None)
    home: Path = field(default_factory=lambda: Path(
        os.environ.get("ANYROR_HOME", "~/.anyror-cli")).expanduser())
    connect_timeout: float = field(
        default_factory=lambda: _float_env("ANYROR_CONNECT_TIMEOUT", 30.0))
    read_timeout: float = field(
        default_factory=lambda: _float_env("ANYROR_READ_TIMEOUT", 60.0))
    submit_timeout: float = field(
        default_factory=lambda: _float_env("ANYROR_SUBMIT_TIMEOUT", 180.0))
    # Minimum seconds between two requests from this machine (all processes).
    min_interval: float = field(
        default_factory=lambda: _float_env("ANYROR_MIN_INTERVAL", 2.0))
    # Seconds a captcha session stays usable (ASP.NET sessions last ~20 min).
    session_ttl: float = field(
        default_factory=lambda: _float_env("ANYROR_SESSION_TTL", 900.0))
    ignore_maintenance: bool = field(
        default_factory=lambda: os.environ.get("ANYROR_IGNORE_MAINTENANCE", "") == "1")
    urban_url: str | None = field(
        default_factory=lambda: os.environ.get("ANYROR_URBAN_URL", "").strip() or None)

    def __post_init__(self) -> None:
        if not self.base_url.endswith("/"):
            self.base_url += "/"

    def url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            return path
        return self.base_url + path.lstrip("/")

    @property
    def rural_url(self) -> str:
        return self.url(RURAL_PATH)

    @property
    def urban_page_url(self) -> str:
        return self.urban_url or self.url(URBAN_PATH)

    @property
    def verify_url(self) -> str:
        return self.url(VERIFY_PATH)

    @property
    def sessions_dir(self) -> Path:
        return self.home / "sessions"

    @property
    def cache_dir(self) -> Path:
        return self.home / "cache"

    @property
    def output_dir(self) -> Path:
        return self.home / "output"

    def ensure_dirs(self) -> None:
        for d in (self.home, self.sessions_dir, self.cache_dir, self.output_dir):
            d.mkdir(parents=True, exist_ok=True)
