"""Typed errors.

Every failure the CLI reports carries a stable machine-readable ``code`` so an
AI agent can branch on it without parsing English (or Gujarati) messages.
"""

from __future__ import annotations

from typing import Any


class AnyRoRError(Exception):
    """Base class. ``code`` is stable; ``message`` and ``hint`` are for people."""

    code = "error"
    retryable = False

    def __init__(self, message: str, *, hint: str | None = None,
                 details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.hint:
            out["hint"] = self.hint
        if self.details:
            out["details"] = self.details
        return out


class InvalidInput(AnyRoRError):
    code = "invalid_input"


class NotFound(AnyRoRError):
    """A district, taluka, village, survey number or option did not match."""

    code = "not_found"


class Ambiguous(AnyRoRError):
    """A name matched more than one option; pick one by code."""

    code = "ambiguous"


class NetworkError(AnyRoRError):
    code = "network_error"
    retryable = True


class GeoBlocked(NetworkError):
    """The portal reset the connection before TLS completed.

    AnyRoR only serves Indian (in practice: Indian residential) IP addresses.
    Datacenter, cloud and most VPN exits are reset at the TLS handshake.
    """

    code = "geo_blocked"
    retryable = False


class WAFBlocked(AnyRoRError):
    """The portal's web application firewall served its block page.

    Never retried automatically: every retry deepens the block for the
    source IP.
    """

    code = "waf_blocked"
    retryable = False


class Maintenance(AnyRoRError):
    """AnyRoR is down for its daily maintenance window."""

    code = "maintenance_window"
    retryable = True


class CaptchaRejected(AnyRoRError):
    code = "captcha_rejected"
    retryable = True


class SessionExpired(AnyRoRError):
    code = "session_expired"
    retryable = True


class LayoutChanged(AnyRoRError):
    """The page no longer looks the way this CLI expects."""

    code = "layout_changed"


class PortalError(AnyRoRError):
    """The portal answered with an error message of its own."""

    code = "portal_error"
