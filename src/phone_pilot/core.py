"""Policy and execution: which actions need a human, and the only path that runs them."""

from __future__ import annotations

from dataclasses import dataclass

from phone_pilot.actions import INPUT_KINDS, SEND_KINDS, Action, Kind
from phone_pilot.adb import AdbRunner
from phone_pilot.approval import Approver, Grant, request_grant
from phone_pilot.audit import AuditLog, preview

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DENIED = 3

_PROPS = ("[ro.product.model]", "[ro.build.version.release]")
_NOTIFICATION_MARKERS = ("pkg=", "android.title=", "android.text=")
MAX_NOTIFICATION_LINES = 80


@dataclass(frozen=True)
class Policy:
    """Sending things out always needs a human. ``strict`` also gates taps, swipes, keys, opens."""

    strict: bool = False

    def needs_approval(self, action: Action) -> bool:
        if action.kind in SEND_KINDS:
            return True
        return self.strict and action.kind in INPUT_KINDS


@dataclass(frozen=True)
class Result:
    code: int
    output: str


def _loggable(detail: str) -> str:
    """URLs often carry tokens after '?' or '#': the audit log never keeps that part."""
    if detail.startswith("https://"):
        return detail.split("?", 1)[0].split("#", 1)[0]
    return detail


def _render(action: Action, stdout: bytes) -> str:
    text = stdout.decode(errors="replace")
    match action.kind:
        case Kind.INFO:
            return "\n".join(line for line in text.splitlines() if line.startswith(_PROPS))
        case Kind.APPS:
            return "\n".join(sorted(line.removeprefix("package:") for line in text.splitlines()))
        case Kind.NOTIFICATIONS | Kind.NOTIFICATIONS_FULL:
            lines = [
                ln.strip()
                for ln in text.splitlines()
                if any(m in ln for m in _NOTIFICATION_MARKERS)
            ]
            return "\n".join(lines[:MAX_NOTIFICATION_LINES])
        case _:
            return text.strip()


class Pilot:
    def __init__(
        self, adb: AdbRunner, approver: Approver, audit: AuditLog, policy: Policy | None = None
    ) -> None:
        self._adb = adb
        self._approver = approver
        self._audit = audit
        self._policy = policy or Policy()

    def run(self, action: Action) -> Result:
        grant: Grant | None = None
        if self._policy.needs_approval(action):
            grant = request_grant(self._approver, action)
            if grant is None:
                self._log(action, "denied")
                return Result(EXIT_DENIED, "denied: a human did not approve this action")
            self._log(action, "approved")
        else:
            self._log(action, "not_required")
        return self._execute(action, grant)

    def _execute(self, action: Action, grant: Grant | None) -> Result:
        if self._policy.needs_approval(action) and (
            grant is None or not grant.redeem(action.fingerprint())
        ):
            raise PermissionError("gated action without a matching, unused grant")
        if action.kind is Kind.ASK:
            return Result(EXIT_OK, "approved")  # the approval is the whole result
        done = self._adb.run(action.adb_args, device_scoped=action.device_scoped)
        if done.returncode != 0:
            self._log(action, "error", rc=done.returncode)
            return Result(EXIT_ERROR, done.stderr or f"adb exited with {done.returncode}")
        if action.output_path is not None:
            try:
                with action.output_path.open("xb") as handle:
                    handle.write(done.stdout)
            except OSError as error:
                self._log(action, "error", rc=EXIT_ERROR)
                return Result(EXIT_ERROR, f"could not save file: {error}")
            self._log(action, "executed", rc=0)
            return Result(EXIT_OK, f"saved {action.output_path}")
        self._log(action, "executed", rc=0)
        return Result(EXIT_OK, _render(action, done.stdout))

    def _log(self, action: Action, decision: str, *, rc: int | None = None) -> None:
        event: dict[str, str | int] = {
            "kind": action.kind.value,
            "target": action.target,
            "preview": preview(_loggable(action.detail)),
            "request": action.fingerprint()[:12],
            "decision": decision,
        }
        if rc is not None:
            event["rc"] = rc
        self._audit.append(event)
