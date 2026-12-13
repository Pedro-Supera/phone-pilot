"""Append-only JSONL log where every line carries the hash of the previous one.

It makes after-the-fact edits detectable (change or delete a line and ``verify`` fails). It does
not stop someone with write access from replacing the whole file, and it is not a secret store:
only a short preview of typed text is kept.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

GENESIS = "0" * 64
PREVIEW_CHARS = 60

Event = dict[str, str | int]


def default_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "phone-pilot" / "audit.jsonl"


def _digest(record: dict[str, str | int]) -> str:
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def preview(value: str) -> str:
    one_line = " ".join(value.split())
    return one_line[:PREVIEW_CHARS] + ("..." if len(one_line) > PREVIEW_CHARS else "")


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, event: Event) -> str:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(fd, "r+", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            previous = GENESIS
            for line in handle:
                if line.strip():
                    previous = json.loads(line)["hash"]
            record: dict[str, str | int] = {
                "ts": datetime.now(UTC).isoformat(timespec="seconds"),
                **event,
                "prev": previous,
            }
            record["hash"] = _digest(record)
            handle.write(json.dumps(record, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return str(record["hash"])

    def verify(self) -> tuple[bool, int, str]:
        """Return (ok, lines_checked, message)."""
        if not self.path.exists():
            return True, 0, "no log yet"
        previous = GENESIS
        checked = 0
        for number, raw in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not raw.strip():
                continue
            try:
                record: dict[str, str | int] = json.loads(raw)
                claimed = str(record.pop("hash"))
            except (ValueError, KeyError):
                return False, checked, f"line {number}: unreadable"
            if record.get("prev") != previous or _digest(record) != claimed:
                return False, checked, f"line {number}: chain broken (edited or removed lines)"
            previous = claimed
            checked += 1
        return True, checked, "chain intact"
