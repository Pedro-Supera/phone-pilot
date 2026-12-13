"""Command line: ``phone-pilot <command>``. Output goes to stdout; problems to stderr."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from phone_pilot import __version__, actions
from phone_pilot.actions import Action, ActionError
from phone_pilot.adb import AdbError, AdbResult, AdbRunner, SubprocessAdb
from phone_pilot.approval import choose_approver
from phone_pilot.audit import AuditLog, default_path
from phone_pilot.core import EXIT_ERROR, Pilot, Policy

EXIT_USAGE = 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phone-pilot", description="Operate an Android phone over ADB, behind human approval."
    )
    parser.add_argument("--version", action="version", version=f"phone-pilot {__version__}")
    parser.add_argument("--adb", help="path to adb (default: from PATH, or $PHONE_PILOT_ADB)")
    parser.add_argument("--serial", help="device serial or host:port (or $PHONE_PILOT_SERIAL)")
    parser.add_argument("--log", type=Path, help="audit log path (default: XDG state dir)")
    parser.add_argument(
        "--approver",
        choices=["auto", "zenity", "tty", "deny"],
        default="auto",
        help="how a human is asked (default: auto; 'deny' refuses everything gated)",
    )
    parser.add_argument(
        "--strict", action="store_true", help="also require approval for taps, swipes, keys, opens"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="list connected devices")
    sub.add_parser("info", help="phone model and Android version")
    sub.add_parser("apps", help="list user-installed apps")
    sub.add_parser("verify-log", help="check the audit log's hash chain")
    shot = sub.add_parser("shot", help="save a screenshot (.png)")
    shot.add_argument("path")
    notes = sub.add_parser("notifications", help="read notifications (redacted by default)")
    notes.add_argument("--full", action="store_true", help="include private text (needs approval)")
    open_cmd = sub.add_parser("open", help="open an app by package name")
    open_cmd.add_argument("package")
    key = sub.add_parser("key", help="press a navigation key")
    key.add_argument("name")
    swipe = sub.add_parser("swipe", help="swipe between two points")
    for name in ("x1", "y1", "x2", "y2"):
        swipe.add_argument(name, type=int)
    tap = sub.add_parser("tap", help="tap a point")
    tap.add_argument("x", type=int)
    tap.add_argument("y", type=int)
    text = sub.add_parser("text", help="type text into the focused field (needs approval)")
    text.add_argument("value")
    link = sub.add_parser("link", help="open an https link on the phone (needs approval)")
    link.add_argument("url")
    link.add_argument("--package", help="app that should open it, e.g. com.whatsapp")
    ask = sub.add_parser(
        "ask", help="ask the human on behalf of another tool; exit 0 only if approved"
    )
    ask.add_argument("domain", help="what is acted on, e.g. desktop or tv")
    ask.add_argument("verb", help="what will be done, e.g. type or cast")
    ask.add_argument("target", help="where, in plain words, e.g. 'focused window'")
    ask.add_argument("--detail", default="", help="exact text or URL shown to the human")
    return parser


class _NoAdb:
    """`ask` never talks to a phone: if anything ever calls this, fail loudly."""

    def run(self, args: Sequence[str], *, device_scoped: bool = True) -> AdbResult:
        raise AssertionError("ask must not run adb")


def _build(args: argparse.Namespace) -> Action:
    match args.command:
        case "status":
            return actions.status()
        case "info":
            return actions.info()
        case "apps":
            return actions.apps()
        case "shot":
            return actions.shot(args.path)
        case "notifications":
            return actions.notifications(full=args.full)
        case "open":
            return actions.open_app(args.package)
        case "key":
            return actions.key(args.name)
        case "swipe":
            return actions.swipe(args.x1, args.y1, args.x2, args.y2)
        case "tap":
            return actions.tap(args.x, args.y)
        case "text":
            return actions.text(args.value)
        case "link":
            return actions.link(args.url, package=args.package)
        case "ask":
            return actions.ask(args.domain, args.verb, args.target, args.detail)
        case _:
            raise ActionError(f"unknown command: {args.command}")


def main(argv: Sequence[str] | None = None, *, adb: AdbRunner | None = None) -> int:
    args = _parser().parse_args(argv)
    audit = AuditLog(args.log or default_path())
    if args.command == "verify-log":
        ok, checked, message = audit.verify()
        print(f"{'OK' if ok else 'FAILED'}: {message} ({checked} entries checked)")
        return 0 if ok else EXIT_ERROR
    try:
        action = _build(args)
        runner = adb or (
            _NoAdb()
            if args.command == "ask"
            else SubprocessAdb(
                args.adb or os.environ.get("PHONE_PILOT_ADB"),
                args.serial or os.environ.get("PHONE_PILOT_SERIAL"),
            )
        )
    except (ActionError, AdbError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE
    pilot = Pilot(runner, choose_approver(args.approver), audit, Policy(strict=args.strict))
    result = pilot.run(action)
    print(result.output, file=sys.stderr if result.code else sys.stdout)
    return result.code


if __name__ == "__main__":
    raise SystemExit(main())
