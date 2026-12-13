from __future__ import annotations

import stat
from pathlib import Path

import pytest

from phone_pilot.audit import AuditLog, preview
from phone_pilot.cli import main

from .conftest import FakeAdb


def test_empty_log_verifies(tmp_path: Path) -> None:
    assert AuditLog(tmp_path / "none.jsonl").verify()[0]


def test_editing_a_line_breaks_the_chain(audit: AuditLog) -> None:
    for number in range(3):
        audit.append({"kind": "text", "decision": "approved", "n": number})
    lines = audit.path.read_text().splitlines()
    lines[1] = lines[1].replace('"approved"', '"denied"')
    audit.path.write_text("\n".join(lines) + "\n")
    ok, _, message = audit.verify()
    assert not ok
    assert "line 2" in message


def test_deleting_a_line_breaks_the_chain(audit: AuditLog) -> None:
    for number in range(3):
        audit.append({"n": number})
    lines = audit.path.read_text().splitlines()
    audit.path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert not audit.verify()[0]


def test_log_is_private_to_the_user(audit: AuditLog) -> None:
    audit.append({"n": 1})
    assert stat.S_IMODE(audit.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(audit.path.parent.stat().st_mode) == 0o700


def test_preview_is_short_and_single_line() -> None:
    shown = preview("line one\nline two " + "x" * 200)
    assert "\n" not in shown
    assert len(shown) <= 63


def test_cli_denied_text_exits_3_and_never_calls_adb(tmp_path: Path) -> None:
    adb = FakeAdb()
    code = main(["--log", str(tmp_path / "l.jsonl"), "--approver", "deny", "text", "hi"], adb=adb)
    assert code == 3
    assert adb.calls == []


def test_cli_rejects_bad_input_with_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adb = FakeAdb()
    code = main(["--log", str(tmp_path / "l.jsonl"), "key", "POWER"], adb=adb)
    assert code == 2
    assert "not allowed" in capsys.readouterr().err
    assert adb.calls == []


def test_cli_verify_log_reports_tampering(tmp_path: Path) -> None:
    log = tmp_path / "l.jsonl"
    main(["--log", str(log), "--approver", "deny", "text", "hi"], adb=FakeAdb())
    assert main(["--log", str(log), "verify-log"]) == 0
    log.write_text(log.read_text().replace("denied", "approved"))
    assert main(["--log", str(log), "verify-log"]) == 1
