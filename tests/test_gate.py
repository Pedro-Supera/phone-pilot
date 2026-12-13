from __future__ import annotations

from pathlib import Path

import pytest

from phone_pilot import actions
from phone_pilot.actions import Action, ActionError
from phone_pilot.approval import Grant, request_grant
from phone_pilot.audit import AuditLog
from phone_pilot.core import EXIT_DENIED, EXIT_ERROR, EXIT_OK, Pilot, Policy

from .conftest import FakeAdb, ScriptedApprover


def test_denied_text_never_reaches_adb(audit: AuditLog) -> None:
    adb, approver = FakeAdb(), ScriptedApprover(False)
    result = Pilot(adb, approver, audit).run(actions.text("hello"))
    assert result.code == EXIT_DENIED
    assert adb.calls == []
    assert len(approver.asked) == 1


def test_approved_text_runs_exactly_once(audit: AuditLog) -> None:
    adb, approver = FakeAdb(), ScriptedApprover(True)
    result = Pilot(adb, approver, audit).run(actions.text("hello"))
    assert result.code == EXIT_OK
    assert len(adb.calls) == 1
    assert adb.calls[0][:3] == ("shell", "input", "text")


def test_approver_is_shown_the_exact_text(audit: AuditLog) -> None:
    approver = ScriptedApprover(True)
    Pilot(FakeAdb(), approver, audit).run(actions.text("send 50 reais"))
    assert "send 50 reais" in approver.asked[0].summary


@pytest.mark.parametrize(
    "action",
    [actions.link("https://example.com"), actions.notifications(full=True)],
    ids=["link", "full-notifications"],
)
def test_other_sending_actions_are_gated(audit: AuditLog, action: Action) -> None:
    adb, approver = FakeAdb(), ScriptedApprover(False)
    result = Pilot(adb, approver, audit).run(action)
    assert result.code == EXIT_DENIED
    assert adb.calls == []


def test_read_actions_do_not_ask_a_human(audit: AuditLog) -> None:
    adb, approver = FakeAdb(b"[ro.product.model]: [Pixel]\n"), ScriptedApprover(False)
    result = Pilot(adb, approver, audit).run(actions.info())
    assert result.code == EXIT_OK
    assert approver.asked == []
    assert "Pixel" in result.output


def test_strict_mode_gates_taps_but_default_does_not(audit: AuditLog) -> None:
    default_adb, default_approver = FakeAdb(), ScriptedApprover(False)
    assert Pilot(default_adb, default_approver, audit).run(actions.tap(1, 2)).code == EXIT_OK
    strict_adb, strict_approver = FakeAdb(), ScriptedApprover(False)
    strict = Pilot(strict_adb, strict_approver, audit, Policy(strict=True))
    assert strict.run(actions.tap(1, 2)).code == EXIT_DENIED
    assert strict_adb.calls == []


def test_grant_cannot_be_forged() -> None:
    with pytest.raises(PermissionError):
        Grant("any-fingerprint")


def test_grant_is_single_use_and_bound_to_one_action() -> None:
    action = actions.text("hello")
    grant = request_grant(ScriptedApprover(True), action)
    assert grant is not None
    assert not grant.redeem(actions.text("different").fingerprint())
    assert grant.redeem(action.fingerprint())
    assert not grant.redeem(action.fingerprint())


def test_executor_refuses_gated_action_without_matching_grant(audit: AuditLog) -> None:
    adb = FakeAdb()
    pilot = Pilot(adb, ScriptedApprover(True), audit)
    other = request_grant(ScriptedApprover(True), actions.text("approved text"))
    with pytest.raises(PermissionError):
        pilot._execute(actions.text("sneaky text"), other)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(PermissionError):
        pilot._execute(actions.text("sneaky text"), None)  # pyright: ignore[reportPrivateUsage]
    assert adb.calls == []


def test_adb_failure_is_reported_not_hidden(audit: AuditLog) -> None:
    result = Pilot(FakeAdb(returncode=1), ScriptedApprover(True), audit).run(actions.apps())
    assert result.code == EXIT_ERROR
    assert "boom" in result.output


def test_screenshot_is_written_without_overwriting(audit: AuditLog, tmp_path: Path) -> None:
    target = tmp_path / "s.png"
    pilot = Pilot(FakeAdb(b"\x89PNG-bytes"), ScriptedApprover(False), audit)
    assert pilot.run(actions.shot(str(target))).code == EXIT_OK
    assert target.read_bytes() == b"\x89PNG-bytes"
    with pytest.raises(ActionError):  # the file now exists: a second shot must refuse
        actions.shot(str(target))


def test_screenshot_race_is_caught_at_write_time(audit: AuditLog, tmp_path: Path) -> None:
    """The path was free when validated but taken before writing: never overwrite."""
    target = tmp_path / "s.png"
    action = actions.shot(str(target))
    target.write_bytes(b"someone else's file")
    result = Pilot(FakeAdb(b"new"), ScriptedApprover(False), audit).run(action)
    assert result.code == EXIT_ERROR
    assert target.read_bytes() == b"someone else's file"


def test_every_decision_is_logged_and_chain_verifies(audit: AuditLog) -> None:
    pilot = Pilot(FakeAdb(), ScriptedApprover(False), audit)
    pilot.run(actions.text("secret plan"))
    pilot.run(actions.apps())
    ok, checked, _ = audit.verify()
    body = audit.path.read_text()
    assert ok
    assert checked == 3
    assert '"decision": "denied"' in body
    assert '"decision": "not_required"' in body
