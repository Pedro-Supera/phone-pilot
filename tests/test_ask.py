"""The shared approver: `ask` lets other tools (desktop, TV) borrow the human gate."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from phone_pilot import actions, approval, cli
from phone_pilot.actions import ActionError, Kind
from phone_pilot.approval import Approver, ZenityApprover
from phone_pilot.audit import AuditLog
from phone_pilot.core import EXIT_DENIED, EXIT_OK, Pilot

from .conftest import FakeAdb, ScriptedApprover


def _chooses(approver: Approver) -> Callable[[str], Approver]:
    """A stand-in for choose_approver that always hands back the given approver."""

    def choose(_name: str) -> Approver:
        return approver

    return choose


def _ask(detail: str = "hello") -> actions.Action:
    return actions.ask("desktop", "type", "focused window", detail)


# --- building the action ---------------------------------------------------------------------


def test_ask_is_a_gated_action_that_carries_no_adb_command() -> None:
    action = _ask()
    assert action.kind is Kind.ASK
    assert action.kind in actions.SEND_KINDS
    assert action.adb_args == ()


def test_ask_summary_shows_the_exact_text_to_the_human() -> None:
    assert "pix 50 reais" in _ask("pix 50 reais").summary


def test_approval_is_bound_to_the_detail_the_target_and_the_verb() -> None:
    base = _ask("one").fingerprint()
    assert _ask("two").fingerprint() != base
    assert actions.ask("desktop", "type", "other window", "one").fingerprint() != base
    assert actions.ask("desktop", "click", "focused window", "one").fingerprint() != base
    assert actions.ask("tv", "type", "focused window", "one").fingerprint() != base


@pytest.mark.parametrize(
    ("domain", "verb", "target", "detail"),
    [
        ("Desktop", "type", "t", "d"),  # upper case
        ("desk top", "type", "t", "d"),  # space
        ("", "type", "t", "d"),
        ("desktop", "ty;pe", "t", "d"),
        ("desktop", "type", "", "d"),  # no target
        ("desktop", "type", "a\nb", "d"),  # newline in target
        ("desktop", "type", "t" * 121, "d"),
        ("desktop", "type", "t", "line1\nline2"),  # Enter would submit what was typed
        ("desktop", "type", "t", "tab\there"),
        ("desktop", "type", "t", "esc\x1b[A"),
        ("desktop", "type", "t", "x" * 501),
    ],
)
def test_ask_rejects_bad_input(domain: str, verb: str, target: str, detail: str) -> None:
    with pytest.raises(ActionError):
        actions.ask(domain, verb, target, detail)


def test_ask_accepts_the_longest_allowed_detail_and_accents() -> None:
    assert actions.ask("tv", "cast", "TV da sala", "x" * 500).detail == "x" * 500
    assert "ação" in actions.ask("desktop", "type", "janela", "ação").summary


# --- the gate --------------------------------------------------------------------------------


def test_denied_ask_is_refused_and_never_touches_adb(audit: AuditLog) -> None:
    adb, approver = FakeAdb(), ScriptedApprover(False)
    result = Pilot(adb, approver, audit).run(_ask())
    assert result.code == EXIT_DENIED
    assert adb.calls == []
    assert len(approver.asked) == 1


def test_approved_ask_succeeds_without_running_adb(audit: AuditLog) -> None:
    adb, approver = FakeAdb(), ScriptedApprover(True)
    result = Pilot(adb, approver, audit).run(_ask())
    assert result.code == EXIT_OK
    assert result.output == "approved"
    assert adb.calls == []


def test_ask_is_gated_even_without_strict_mode(audit: AuditLog) -> None:
    approver = ScriptedApprover(False)
    Pilot(FakeAdb(), approver, audit).run(_ask())
    assert len(approver.asked) == 1


def test_ask_decisions_are_chained_in_the_audit_log(audit: AuditLog) -> None:
    Pilot(FakeAdb(), ScriptedApprover(True), audit).run(_ask("one"))
    Pilot(FakeAdb(), ScriptedApprover(False), audit).run(_ask("two"))
    lines = audit.path.read_text().splitlines()
    assert '"decision":"approved"' in lines[0].replace(" ", "")
    assert '"decision":"denied"' in lines[1].replace(" ", "")
    assert audit.verify()[0]


def test_audit_log_keeps_no_url_query_or_token(audit: AuditLog) -> None:
    url = "https://example.test/v?token=SECRET123"
    Pilot(FakeAdb(), ScriptedApprover(True), audit).run(actions.ask("tv", "cast", "TV", url))
    log = audit.path.read_text()
    assert "SECRET123" not in log
    assert "https://example.test/v" in log


# --- the dialog the human sees ---------------------------------------------------------------


def test_dialog_names_the_domain_and_shows_the_exact_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[list[str]] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        captured.append(command)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(approval.subprocess, "run", fake_run)
    assert ZenityApprover().ask(_ask("pix 50 reais")) is True
    command = captured[0]
    text = next(part for part in command if part.startswith("--text="))
    assert "pix 50 reais" in text
    assert "desktop" in text
    assert "phone" not in text.lower()
    # desktop.sh refuses to act on a window whose title contains this word
    assert any("phone-pilot" in part and part.startswith("--title=") for part in command)


def test_dialog_escapes_markup_in_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[list[str]] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        captured.append(command)
        return subprocess.CompletedProcess(command, 1, b"", b"")

    monkeypatch.setattr(approval.subprocess, "run", fake_run)
    assert ZenityApprover().ask(_ask("<b>x</b> & y")) is False
    text = next(part for part in captured[0] if part.startswith("--text="))
    assert "<b>x</b>" not in text
    assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in text


# --- the command line ------------------------------------------------------------------------


def _argv(*extra: str, approver: str = "deny") -> list[str]:
    return ["--approver", approver, "ask", "desktop", "type", "focused window", *extra]


def test_cli_ask_denied_exits_3(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["--log", str(tmp_path / "a.jsonl"), *_argv("--detail=oi")], adb=FakeAdb())
    assert code == 3
    assert "denied" in capsys.readouterr().err


def test_cli_ask_approved_exits_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    approver = ScriptedApprover(True)
    monkeypatch.setattr(cli, "choose_approver", _chooses(approver))
    code = cli.main(["--log", str(tmp_path / "a.jsonl"), *_argv("--detail=oi")], adb=FakeAdb())
    assert code == 0
    assert capsys.readouterr().out.strip() == "approved"
    assert approver.asked[0].detail == "oi"


def test_cli_ask_does_not_need_adb_at_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: object, **__: object) -> None:
        raise AssertionError("ask must not look for adb")

    monkeypatch.setattr(cli, "SubprocessAdb", boom)
    monkeypatch.setattr(cli, "choose_approver", _chooses(ScriptedApprover(True)))
    assert cli.main(["--log", str(tmp_path / "a.jsonl"), *_argv()]) == 0


def test_cli_ask_accepts_a_detail_that_starts_with_a_dash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approver = ScriptedApprover(True)
    monkeypatch.setattr(cli, "choose_approver", _chooses(approver))
    log = str(tmp_path / "a.jsonl")
    assert cli.main(["--log", log, *_argv("--detail=--help")]) == 0
    assert approver.asked[0].detail == "--help"


@pytest.mark.parametrize("detail", ["line1\nline2", "x" * 501])
def test_cli_ask_invalid_input_exits_2_and_never_asks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, detail: str
) -> None:
    approver = ScriptedApprover(True)
    monkeypatch.setattr(cli, "choose_approver", _chooses(approver))
    code = cli.main(["--log", str(tmp_path / "a.jsonl"), *_argv(f"--detail={detail}")])
    assert code == 2
    assert approver.asked == []
