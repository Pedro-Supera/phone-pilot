"""Human approval gate.

A ``Grant`` can only be created by ``request_grant`` after an ``Approver`` said yes, it is bound
to the exact fingerprint of one action, and it works once. The executor refuses to run a gated
action without a matching grant, so the gate is part of the code path and not a flag the caller
can pass.

Limit worth knowing: this is enforced inside one process. It does not stop an agent that can also
drive your screen or keyboard (for example with xdotool) from clicking the dialog itself. Do not
give the same agent that control. See SECURITY notes in the README.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
from html import escape
from typing import Protocol

from phone_pilot.actions import Action, Kind

_MINT = object()
ZENITY_TIMEOUT_SECONDS = 120


class Approver(Protocol):
    def ask(self, action: Action) -> bool:
        """Return True only if a human explicitly approved exactly this action."""
        ...


class Grant:
    """Single-use permission for one action. Cannot be constructed outside this module."""

    __slots__ = ("_fingerprint", "_used")

    def __init__(self, fingerprint: str, *, _mint: object = None) -> None:
        if _mint is not _MINT:
            raise PermissionError("grants are issued by request_grant() only")
        self._fingerprint = fingerprint
        self._used = False

    def redeem(self, fingerprint: str) -> bool:
        if self._used or not secrets.compare_digest(self._fingerprint, fingerprint):
            return False
        self._used = True
        return True


def request_grant(approver: Approver, action: Action) -> Grant | None:
    if approver.ask(action):
        return Grant(action.fingerprint(), _mint=_MINT)
    return None


class DenyApprover:
    """Always says no. Safe default for headless runs and CI."""

    def ask(self, action: Action) -> bool:
        return False


def _subject(action: Action) -> str:
    """What the dialog says is being acted on: the phone, or the domain of a borrowed approval."""
    if action.kind is Kind.ASK:
        return escape(action.target.split("/", 1)[0])
    return "phone"


class ZenityApprover:
    """Shows a dialog on the desktop with the exact action."""

    def ask(self, action: Action) -> bool:
        body = (
            f"<b>An AI agent wants to act on your {_subject(action)}.</b>\n\n"
            f"{escape(action.summary)}\n\n"
            f"Target: {escape(action.target or '-')}\n"
            f"Request id: {action.fingerprint()[:12]}"
        )
        command = [
            "zenity",
            "--question",
            "--title=phone-pilot: approve this action?",
            "--ok-label=Approve",
            "--cancel-label=Deny",
            f"--timeout={ZENITY_TIMEOUT_SECONDS}",
            "--width=480",
            f"--text={body}",
        ]
        try:
            done = subprocess.run(command, check=False, capture_output=True)  # noqa: S603
        except OSError:
            return False
        return done.returncode == 0  # 1 = Deny, 5 = timeout: both mean no


class TtyApprover:
    """Asks on the controlling terminal (/dev/tty). Fails closed when there is none."""

    def ask(self, action: Action) -> bool:
        try:
            with open("/dev/tty", "r+", encoding="utf-8") as tty:
                tty.write(
                    f"\nphone-pilot: an AI agent wants to act on your {_subject(action)}.\n"
                    f"  {action.summary}\n  Request id: {action.fingerprint()[:12]}\n"
                    "Type 'yes' to approve, anything else denies: "
                )
                tty.flush()
                return tty.readline().strip().lower() == "yes"
        except OSError:
            return False


def choose_approver(name: str = "auto") -> Approver:
    if name == "deny":
        return DenyApprover()
    if name == "tty":
        return TtyApprover()
    if name == "zenity" or (
        name == "auto" and os.environ.get("DISPLAY") and shutil.which("zenity")
    ):
        return ZenityApprover()
    if name == "auto":
        return TtyApprover()
    raise ValueError(f"unknown approver: {name!r}")
