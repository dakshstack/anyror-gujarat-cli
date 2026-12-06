"""Pending lookups waiting for a captcha answer.

Every AnyRoR lookup ends with a captcha. An AI agent usually has to read the
captcha image itself (or ask its user), which takes a separate tool call. So
a lookup is split in two:

1. ``anyror fetch ...`` walks the form, saves the portal cookies and the
   last page here, writes the captcha image to disk, and returns
   ``status: captcha_required`` with a ``session_id``.
2. ``anyror submit <session_id> --captcha XXXX`` restores the session and
   posts the form with the answer.

Session files are JSON under ``~/.anyror-cli/sessions`` and are written under
an exclusive lock so two agent processes cannot corrupt one.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from .config import Config
from .errors import NotFound, SessionExpired

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]


def _locked_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fh = open(path, "r+", encoding="utf-8")
    except FileNotFoundError:
        fh = open(path, "w", encoding="utf-8")
    with fh:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            fh.seek(0)
            fh.truncate()
            json.dump(data, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        finally:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    try:
        os.chmod(path, 0o600)  # holds live portal cookies
    except OSError:
        pass


class SessionStore:
    def __init__(self, config: Config):
        self.config = config
        self.dir = config.sessions_dir

    def new_id(self) -> str:
        return secrets.token_hex(4)

    def path(self, sid: str) -> Path:
        if not sid or not all(c in "0123456789abcdef" for c in sid.lower()):
            raise NotFound(f"Invalid session id '{sid}'.")
        return self.dir / f"{sid.lower()}.json"

    def save(self, data: dict[str, Any]) -> None:
        data.setdefault("created_at", time.time())
        data["updated_at"] = time.time()
        _locked_write_json(self.path(data["id"]), data)

    def load(self, sid: str, *, allow_expired: bool = False) -> dict[str, Any]:
        p = self.path(sid)
        if not p.exists():
            raise NotFound(f"No pending session '{sid}'.",
                           hint="Sessions are deleted after use or expiry. Start the "
                                "lookup again with 'anyror fetch'.")
        data = json.loads(p.read_text(encoding="utf-8"))
        if not allow_expired and self.is_expired(data):
            raise SessionExpired(
                f"Session '{sid}' has expired (portal sessions last about "
                f"{int(self.config.session_ttl // 60)} minutes).",
                hint="Run the same 'anyror fetch' command again for a fresh captcha.",
                details={"request": data.get("request")})
        return data

    def is_expired(self, data: dict[str, Any]) -> bool:
        return time.time() - data.get("updated_at", 0) > self.config.session_ttl

    def delete(self, sid: str) -> bool:
        removed = False
        p = self.path(sid)
        for f in [p, *self.dir.glob(f"{sid.lower()}.captcha.*")]:
            if f.exists():
                f.unlink()
                removed = True
        return removed

    def list(self) -> list[dict[str, Any]]:
        out = []
        if not self.dir.exists():
            return out
        for p in sorted(self.dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({
                "session_id": d.get("id"),
                "service": d.get("service"),
                "request": d.get("request"),
                "age_sec": int(time.time() - d.get("created_at", time.time())),
                "expired": self.is_expired(d),
                "captcha_image": d.get("captcha_image"),
            })
        return out

    def prune(self) -> int:
        n = 0
        for s in self.list():
            if s["expired"] and s["session_id"]:
                n += int(self.delete(s["session_id"]))
        return n

    def write_captcha(self, sid: str, image: bytes, ext: str = "png") -> str:
        self.dir.mkdir(parents=True, exist_ok=True)
        for old in self.dir.glob(f"{sid}.captcha.*"):
            old.unlink()
        p = self.dir / f"{sid}.captcha.{int(time.time())}.{ext}"
        p.write_bytes(image)
        return str(p)
