"""HTTP client for AnyRoR: pacing, proxy, block detection, cookie persistence.

Rules learned the hard way by people who run AnyRoR automations (and encoded
here so an agent cannot break them by accident):

* The portal serves Indian IPs only. Cloud / datacenter IPs are reset during
  the TLS handshake -> ``GeoBlocked``. Set ``ANYROR_PROXY`` to an Indian
  (residential) HTTP(S) proxy when running outside India.
* A firewall block page is never retried (``WAFBlocked``); retrying deepens
  the block for the source IP.
* Requests are paced machine-wide (default >= 2 s apart, across processes).
* The portal is down daily around 14:00-14:30 IST (``Maintenance``).
"""

from __future__ import annotations

import datetime as _dt
import time
from contextlib import contextmanager
from typing import Any, Iterator

import requests

from .config import USER_AGENT, Config
from .errors import GeoBlocked, Maintenance, NetworkError, WAFBlocked
from .webforms import Page, is_waf_block

try:  # POSIX only; on Windows pacing is per-process.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30))
MAINTENANCE_START = _dt.time(14, 0)
MAINTENANCE_END = _dt.time(14, 30)


def in_maintenance_window(now: _dt.datetime | None = None) -> bool:
    now = (now or _dt.datetime.now(IST)).astimezone(IST)
    return MAINTENANCE_START <= now.time() < MAINTENANCE_END


class AnyRoRClient:
    def __init__(self, config: Config, cookies: dict[str, str] | None = None):
        self.config = config
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-IN,en;q=0.9,gu;q=0.8",
        })
        if config.proxy:
            self.session.proxies.update({"http": config.proxy, "https": config.proxy})
        if cookies:
            self.session.cookies.update(cookies)
        self.request_count = 0

    # ------------------------------------------------------------ pacing
    @contextmanager
    def _pace(self) -> Iterator[None]:
        interval = self.config.min_interval
        if interval <= 0:
            yield
            return
        self.config.ensure_dirs()
        stamp = self.config.home / ".last_request"
        if fcntl is None:  # pragma: no cover
            yield
            return
        with open(stamp, "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fh.seek(0)
                raw = fh.read().strip()
                last = float(raw) if raw else 0.0
                wait = last + interval - time.time()
                if wait > 0:
                    time.sleep(min(wait, interval))
                yield
            finally:
                fh.seek(0)
                fh.truncate()
                fh.write(str(time.time()))
                fh.flush()
                fcntl.flock(fh, fcntl.LOCK_UN)

    def check_maintenance(self) -> None:
        if self.config.ignore_maintenance:
            return
        if "anyror.gujarat.gov.in" in self.config.base_url and in_maintenance_window():
            raise Maintenance(
                "AnyRoR is in its daily maintenance window (14:00-14:30 IST).",
                hint="Retry after 14:30 IST, or pass --ignore-maintenance to try anyway.")

    # ------------------------------------------------------------ requests
    def _request(self, method: str, url: str, *, data: dict[str, Any] | None = None,
                 timeout: float | None = None, referer: str | None = None) -> requests.Response:
        headers = {}
        if referer:
            headers["Referer"] = referer
        if method == "POST":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["Origin"] = self.config.base_url.rstrip("/")
        read_timeout = timeout or self.config.read_timeout
        try:
            with self._pace():
                self.request_count += 1
                resp = self.session.request(
                    method, url, data=data, headers=headers,
                    timeout=(self.config.connect_timeout, read_timeout),
                    allow_redirects=True)
        except requests.exceptions.SSLError as exc:
            raise _classify_connection_error(exc, self.config) from exc
        except requests.exceptions.ProxyError as exc:
            raise _classify_connection_error(exc, self.config) from exc
        except requests.exceptions.ConnectionError as exc:
            raise _classify_connection_error(exc, self.config) from exc
        except requests.exceptions.Timeout as exc:
            raise NetworkError(f"Timed out talking to AnyRoR: {exc}",
                               hint="The portal is slow on large records; raise "
                                    "ANYROR_READ_TIMEOUT / ANYROR_SUBMIT_TIMEOUT.") from exc
        if resp.encoding is None or resp.encoding.lower() == "iso-8859-1":
            resp.encoding = "utf-8"
        if is_waf_block(resp.text):
            raise WAFBlocked(
                "AnyRoR's firewall served a block page.",
                hint="Stop sending requests from this IP for a while (hours). Do not "
                     "retry in a loop. Use a different Indian residential proxy via "
                     "ANYROR_PROXY, and keep >= 60 s between full lookups.",
                details={"status": resp.status_code, "url": resp.url})
        if resp.status_code >= 500:
            raise NetworkError(f"AnyRoR returned HTTP {resp.status_code}.",
                               details={"url": resp.url})
        if resp.status_code == 403:
            raise WAFBlocked("AnyRoR refused the request (HTTP 403).",
                             details={"url": resp.url})
        return resp

    def get(self, url: str, referer: str | None = None) -> Page:
        resp = self._request("GET", url, referer=referer)
        return Page(resp.text, resp.url)

    def get_bytes(self, url: str, referer: str | None = None) -> tuple[bytes, str]:
        resp = self._request("GET", url, referer=referer)
        return resp.content, resp.headers.get("Content-Type", "")

    def post(self, url: str, data: dict[str, Any], *, submit: bool = False,
             referer: str | None = None) -> Page:
        resp = self._request("POST", url, data=data, referer=referer or url,
                             timeout=self.config.submit_timeout if submit else None)
        return Page(resp.text, resp.url)

    # ------------------------------------------------------------ cookies
    def export_cookies(self) -> list[dict[str, Any]]:
        return [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
                for c in self.session.cookies]

    def import_cookies(self, cookies: list[dict[str, Any]]) -> None:
        for c in cookies:
            self.session.cookies.set(c["name"], c["value"],
                                     domain=c.get("domain") or "", path=c.get("path") or "/")


def _classify_connection_error(exc: Exception, config: Config) -> NetworkError:
    text = str(exc)
    reset = ("Connection reset" in text or "ECONNRESET" in text
             or "RemoteDisconnected" in text or "EOF occurred" in text
             or "UNEXPECTED_EOF" in text)
    if reset and not config.proxy:
        return GeoBlocked(
            "AnyRoR closed the connection during the TLS handshake. The portal only "
            "accepts Indian IP addresses; this machine's IP is outside India or is a "
            "cloud/datacenter IP.",
            hint="Run the CLI from a machine in India, or set ANYROR_PROXY "
                 "(e.g. http://user:pass@in-proxy.example:443) to an Indian "
                 "residential proxy.")
    if isinstance(exc, requests.exceptions.ProxyError) or (reset and config.proxy):
        return NetworkError(
            f"Proxy connection failed: {text[:300]}",
            hint="Proxies drop connections intermittently; retry once. If it keeps "
                 "failing check the proxy URL, port and credentials.")
    return NetworkError(f"Could not reach AnyRoR: {text[:300]}",
                        hint="Check network access to anyror.gujarat.gov.in.")


def describe_proxy(proxy: str | None) -> str | None:
    """The proxy URL without credentials, for display."""
    if not proxy:
        return None
    return proxy.rsplit("@", 1)[-1]


__all__ = ["AnyRoRClient", "in_maintenance_window", "describe_proxy", "IST"]
