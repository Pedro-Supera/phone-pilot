"""Thin adb runner. Never uses a host shell: arguments go as a list straight to the binary."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

_SERIAL = re.compile(r"^[A-Za-z0-9._:\-]+$")
TIMEOUT_SECONDS = 30


class AdbError(RuntimeError):
    """adb is missing or was configured with an invalid value."""


@dataclass(frozen=True)
class AdbResult:
    returncode: int
    stdout: bytes
    stderr: str


class AdbRunner(Protocol):
    def run(self, args: Sequence[str], *, device_scoped: bool = True) -> AdbResult: ...


class SubprocessAdb:
    """Runs the real adb binary."""

    def __init__(self, binary: str | None = None, serial: str | None = None) -> None:
        found = binary or shutil.which("adb")
        if not found:
            raise AdbError("adb not found: install Android platform-tools or pass --adb PATH")
        if serial is not None and not _SERIAL.fullmatch(serial):
            raise AdbError(f"invalid device serial: {serial!r}")
        self._binary = found
        self._serial = serial

    def run(self, args: Sequence[str], *, device_scoped: bool = True) -> AdbResult:
        command = [self._binary]
        if device_scoped and self._serial:
            command += ["-s", self._serial]
        command += list(args)
        try:
            done = subprocess.run(  # noqa: S603  (list argv, no shell, validated arguments)
                command, capture_output=True, timeout=TIMEOUT_SECONDS, check=False
            )
        except subprocess.TimeoutExpired:
            return AdbResult(124, b"", f"adb timed out after {TIMEOUT_SECONDS}s")
        return AdbResult(done.returncode, done.stdout, done.stderr.decode(errors="replace").strip())
