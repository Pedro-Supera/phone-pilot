"""Validated device actions.

Every argument is checked here, before anything is handed to adb. An ``Action`` is immutable and
carries the exact wording a human is asked to approve, so what is approved is what runs.

Why the quoting matters: ``adb shell <args>`` joins the arguments with spaces and the phone's own
shell parses the result again. Anything that came from outside is therefore either restricted to
a safe alphabet or passed through ``shlex.quote`` so the phone sees one literal word.
"""

from __future__ import annotations

import hashlib
import re
import shlex
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit


class ActionError(ValueError):
    """An argument was rejected before reaching adb."""


class Kind(StrEnum):
    STATUS = "status"
    INFO = "info"
    APPS = "apps"
    SHOT = "shot"
    NOTIFICATIONS = "notifications"
    NOTIFICATIONS_FULL = "notifications_full"
    OPEN = "open"
    KEY = "key"
    SWIPE = "swipe"
    TAP = "tap"
    TEXT = "text"
    LINK = "link"
    ASK = "ask"


READ_KINDS = frozenset({Kind.STATUS, Kind.INFO, Kind.APPS, Kind.SHOT, Kind.NOTIFICATIONS})
INPUT_KINDS = frozenset({Kind.OPEN, Kind.KEY, Kind.SWIPE, Kind.TAP})
SEND_KINDS = frozenset({Kind.TEXT, Kind.LINK, Kind.NOTIFICATIONS_FULL, Kind.ASK})

# No POWER (would lock or power off), no ENTER (would submit what was typed), no CALL, no CAMERA.
ALLOWED_KEYS = frozenset(
    {
        "HOME",
        "BACK",
        "APP_SWITCH",
        "VOLUME_UP",
        "VOLUME_DOWN",
        "DPAD_UP",
        "DPAD_DOWN",
        "DPAD_LEFT",
        "DPAD_RIGHT",
    }
)

MAX_TEXT = 200
MAX_URL = 300
MAX_COORD = 10_000
MAX_ASK_TARGET = 120
MAX_ASK_DETAIL = 500

_PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_URL_CHARS = re.compile(r"^[\x21-\x7e]+$")
_WORD = re.compile(r"^[a-z][a-z0-9-]{0,19}$")


@dataclass(frozen=True)
class Action:
    """One thing the agent wants to do on the phone."""

    kind: Kind
    adb_args: tuple[str, ...]
    summary: str
    target: str = ""
    detail: str = ""
    device_scoped: bool = True
    output_path: Path | None = None

    def fingerprint(self) -> str:
        """Stable hash of everything that matters; an approval is bound to it."""
        parts = [self.kind.value, *self.adb_args, self.target, self.detail, str(self.output_path)]
        return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def _coord(label: str, value: int) -> str:
    if isinstance(value, bool) or not 0 <= value <= MAX_COORD:
        raise ActionError(f"{label} must be an integer between 0 and {MAX_COORD}")
    return str(value)


def status() -> Action:
    return Action(Kind.STATUS, ("devices",), "List connected devices", device_scoped=False)


def info() -> Action:
    return Action(Kind.INFO, ("shell", "getprop"), "Read the phone model and Android version")


def apps() -> Action:
    return Action(
        Kind.APPS, ("shell", "pm", "list", "packages", "-3"), "List user-installed app packages"
    )


def shot(path: str) -> Action:
    out = Path(path).expanduser()
    if out.suffix.lower() != ".png":
        raise ActionError("screenshot path must end in .png")
    if not out.parent.is_dir():
        raise ActionError(f"directory does not exist: {out.parent}")
    if out.exists():
        raise ActionError(f"refusing to overwrite: {out}")
    return Action(
        Kind.SHOT,
        ("exec-out", "screencap", "-p"),
        f"Save a screenshot of the phone to {out}",
        target=str(out),
        output_path=out.resolve(),
    )


def notifications(*, full: bool = False) -> Action:
    """Redacted by default. ``full`` shows private notification contents and is a gated action."""
    if full:
        return Action(
            Kind.NOTIFICATIONS_FULL,
            ("shell", "dumpsys", "notification", "--noredact"),
            "Read the FULL contents of the phone's notifications (private text included)",
            target="notifications",
        )
    return Action(
        Kind.NOTIFICATIONS,
        ("shell", "dumpsys", "notification"),
        "Read the phone's notifications (private text redacted)",
    )


def open_app(package: str) -> Action:
    if not _PACKAGE.fullmatch(package):
        raise ActionError(f"not a valid Android package name: {package!r}")
    return Action(
        Kind.OPEN,
        ("shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"),
        f"Open the app {package}",
        target=package,
    )


def key(name: str) -> Action:
    if name not in ALLOWED_KEYS:
        raise ActionError(f"key not allowed: {name!r} (allowed: {', '.join(sorted(ALLOWED_KEYS))})")
    return Action(Kind.KEY, ("shell", "input", "keyevent", f"KEYCODE_{name}"), f"Press {name}")


def swipe(x1: int, y1: int, x2: int, y2: int) -> Action:
    coords = [_coord(n, v) for n, v in (("x1", x1), ("y1", y1), ("x2", x2), ("y2", y2))]
    return Action(
        Kind.SWIPE,
        ("shell", "input", "swipe", *coords, "300"),
        f"Swipe from ({x1}, {y1}) to ({x2}, {y2})",
    )


def tap(x: int, y: int) -> Action:
    return Action(
        Kind.TAP,
        ("shell", "input", "tap", _coord("x", x), _coord("y", y)),
        f"Tap at ({x}, {y})",
    )


def text(value: str) -> Action:
    """Type into the focused field.

    Printable ASCII only: ``input text`` cannot type accents, and ``%`` is its own escape.
    """
    if not 1 <= len(value) <= MAX_TEXT:
        raise ActionError(f"text must be 1 to {MAX_TEXT} characters")
    if not all(0x20 <= ord(ch) <= 0x7E for ch in value):
        raise ActionError(
            "text must be printable ASCII (no accents, newlines or control characters)"
        )
    if "%" in value:
        raise ActionError("'%' is not supported (it is the escape character of `input text`)")
    encoded = shlex.quote(value.replace(" ", "%s"))
    return Action(
        Kind.TEXT,
        ("shell", "input", "text", encoded),
        f"Type this text into the focused field on the phone: {value!r}",
        target="focused field",
        detail=value,
    )


def link(url: str, package: str | None = None) -> Action:
    """Open an https link; ``package`` pins the app that should handle it (e.g. com.whatsapp)."""
    if len(url) > MAX_URL or not _URL_CHARS.fullmatch(url):
        raise ActionError("link must be at most 300 printable characters with no spaces")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ActionError("only https links are allowed")
    if package is not None and not _PACKAGE.fullmatch(package):
        raise ActionError(f"not a valid Android package name: {package!r}")
    return Action(
        Kind.LINK,
        (
            "shell",
            "am",
            "start",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            shlex.quote(url),
            *([package] if package else []),
        ),
        f"Open this link on the phone: {url}",
        target=parts.hostname,
        detail=url,
    )


def ask(domain: str, verb: str, target: str, detail: str = "") -> Action:
    """Borrow the human gate for something phone-pilot does not run itself (desktop, TV).

    Nothing is executed here: approval is the whole result. The caller (a shell script) acts only
    when the exit code is 0. ``detail`` is the exact text or URL the human is shown and is part of
    the approval's fingerprint, so approving one text never covers another.
    """
    if not _WORD.fullmatch(domain) or not _WORD.fullmatch(verb):
        raise ActionError("domain and verb must be short lowercase words (a-z, 0-9, '-')")
    if not 1 <= len(target) <= MAX_ASK_TARGET or not target.isprintable():
        raise ActionError(f"target must be 1 to {MAX_ASK_TARGET} printable characters, one line")
    if len(detail) > MAX_ASK_DETAIL or not detail.isprintable():
        raise ActionError(
            f"detail must be at most {MAX_ASK_DETAIL} printable characters, one line "
            "(a newline would submit what was typed)"
        )
    shown = f": {detail}" if detail else ""
    return Action(
        Kind.ASK,
        (),
        f"{verb} ({target}){shown}",
        target=f"{domain}/{verb}: {target}",
        detail=detail,
        device_scoped=False,
    )
