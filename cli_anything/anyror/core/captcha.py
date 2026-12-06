"""Captcha strategies.

AnyRoR puts a short alphanumeric captcha on every lookup. The CLI never tries
to defeat it on its own; somebody (a person, or the calling AI model, which
can read the image) supplies the answer. Strategies:

* ``agent``   - stop and return ``captcha_required`` with the image path (and
                optionally base64); finish with ``anyror submit``. Default when
                output is JSON or stdin is not a terminal.
* ``prompt``  - show the image path and ask on the terminal.
* ``command`` - run an external solver: ``--captcha-cmd 'my-solver {image}'``
                (or ``ANYROR_CAPTCHA_CMD``); its stdout is the answer. Use this
                only with a solver you are allowed to use.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys

import click

from .errors import InvalidInput

MODES = ("auto", "agent", "prompt", "command")


def resolve_mode(mode: str, json_output: bool, captcha_cmd: str | None) -> str:
    if mode != "auto":
        if mode == "command" and not (captcha_cmd or os.environ.get("ANYROR_CAPTCHA_CMD")):
            raise InvalidInput("--captcha-mode command needs --captcha-cmd or "
                               "ANYROR_CAPTCHA_CMD.")
        return mode
    if captcha_cmd or os.environ.get("ANYROR_CAPTCHA_CMD"):
        return "command"
    if not json_output and sys.stdin.isatty() and sys.stdout.isatty():
        return "prompt"
    return "agent"


def solve(mode: str, image_path: str, captcha_cmd: str | None = None) -> str | None:
    """Return the answer, or None when the caller must finish via ``submit``."""
    if mode == "agent":
        return None
    if mode == "prompt":
        click.echo(f"Captcha image: {image_path}", err=True)
        answer = click.prompt("Type the captcha", err=True).strip()
        return answer or None
    if mode == "command":
        cmd = captcha_cmd or os.environ.get("ANYROR_CAPTCHA_CMD", "")
        argv = shlex.split(cmd)
        if any("{image}" in a for a in argv):
            argv = [a.replace("{image}", image_path) for a in argv]
        else:
            argv.append(image_path)
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise InvalidInput(f"Captcha command failed to run: {exc}") from exc
        answer = proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
        if proc.returncode != 0 or not answer:
            raise InvalidInput(
                f"Captcha command exited {proc.returncode} without an answer.",
                details={"stderr": proc.stderr[-500:]})
        return answer
    raise InvalidInput(f"Unknown captcha mode '{mode}'. Use one of {', '.join(MODES)}.")
