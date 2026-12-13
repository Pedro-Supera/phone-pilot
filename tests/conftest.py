from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from phone_pilot.actions import Action
from phone_pilot.adb import AdbResult
from phone_pilot.audit import AuditLog


class FakeAdb:
    """Records every call; never touches a device."""

    def __init__(self, stdout: bytes = b"", returncode: int = 0) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._stdout = stdout
        self._returncode = returncode

    def run(self, args: Sequence[str], *, device_scoped: bool = True) -> AdbResult:
        self.calls.append(tuple(args))
        return AdbResult(self._returncode, self._stdout, "boom" if self._returncode else "")


class ScriptedApprover:
    """Answers a fixed yes/no and remembers what it was asked."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[Action] = []

    def ask(self, action: Action) -> bool:
        self.asked.append(action)
        return self.answer


@pytest.fixture
def audit(tmp_path: Path) -> AuditLog:
    return AuditLog(tmp_path / "state" / "audit.jsonl")
