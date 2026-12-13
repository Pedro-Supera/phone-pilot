from __future__ import annotations

import shlex
from pathlib import Path

import pytest

from phone_pilot import actions
from phone_pilot.actions import ActionError, Kind


@pytest.mark.parametrize("bad", ["", "a;b", "com.x y", "../etc", "x", "com..", "com.x'$(id)"])
def test_open_rejects_bad_packages(bad: str) -> None:
    with pytest.raises(ActionError):
        actions.open_app(bad)


def test_open_accepts_real_package() -> None:
    assert actions.open_app("com.whatsapp").target == "com.whatsapp"


@pytest.mark.parametrize("bad", ["POWER", "ENTER", "CALL", "CAMERA", "home", "HOME;reboot", ""])
def test_key_rejects_dangerous_or_unknown(bad: str) -> None:
    with pytest.raises(ActionError):
        actions.key(bad)


def test_coordinates_are_bounded() -> None:
    with pytest.raises(ActionError):
        actions.tap(-1, 10)
    with pytest.raises(ActionError):
        actions.swipe(0, 0, 0, 10_001)
    assert actions.tap(10, 20).adb_args[-2:] == ("10", "20")


@pytest.mark.parametrize(
    "payload", ["hi; reboot", "$(id)", "`id`", "a && b", "x | y", "'; rm -rf / #", 'say "hi"']
)
def test_text_reaches_the_phone_shell_as_one_literal_word(payload: str) -> None:
    """The phone's shell re-parses adb arguments, so injection is the real risk to test."""
    argument = actions.text(payload).adb_args[-1]
    assert shlex.split(argument) == [payload.replace(" ", "%s")]


@pytest.mark.parametrize("bad", ["", "a" * 201, "line\nbreak", "tab\t", "café", "100%", "\x00"])
def test_text_rejects_unsupported_input(bad: str) -> None:
    with pytest.raises(ActionError):
        actions.text(bad)


def test_text_and_link_are_marked_as_sending() -> None:
    assert actions.text("hello").kind is Kind.TEXT
    assert actions.link("https://example.com/a").kind is Kind.LINK


@pytest.mark.parametrize(
    "bad",
    ["http://example.com", "ftp://x.y", "javascript:alert(1)", "https://", "https://a b.com", ""],
)
def test_link_rejects_non_https_and_junk(bad: str) -> None:
    with pytest.raises(ActionError):
        actions.link(bad)


def test_link_with_shell_characters_stays_one_word() -> None:
    url = "https://example.com/a?x=1&y=2;rm"
    assert shlex.split(actions.link(url).adb_args[-1]) == [url]


def test_shot_refuses_overwrite_and_non_png(tmp_path: Path) -> None:
    existing = tmp_path / "a.png"
    existing.write_bytes(b"x")
    with pytest.raises(ActionError):
        actions.shot(str(existing))
    with pytest.raises(ActionError):
        actions.shot(str(tmp_path / "a.txt"))
    with pytest.raises(ActionError):
        actions.shot(str(tmp_path / "missing-dir" / "a.png"))


def test_fingerprint_changes_with_the_payload() -> None:
    assert actions.text("one").fingerprint() != actions.text("two").fingerprint()
    assert actions.text("one").fingerprint() == actions.text("one").fingerprint()


def test_full_notifications_are_a_different_kind_than_redacted() -> None:
    assert actions.notifications().kind is Kind.NOTIFICATIONS
    assert "--noredact" not in actions.notifications().adb_args
    assert actions.notifications(full=True).kind is Kind.NOTIFICATIONS_FULL


def test_link_can_pin_the_handling_app() -> None:
    pinned = actions.link("https://wa.me/message/ABC123", package="com.whatsapp")
    assert pinned.adb_args[-1] == "com.whatsapp"
    assert actions.link("https://wa.me/message/ABC123").adb_args[-1] != "com.whatsapp"
    assert pinned.fingerprint() != actions.link("https://wa.me/message/ABC123").fingerprint()


@pytest.mark.parametrize("bad", ["", "x", "com.x;reboot", "com.x y", "$(id)"])
def test_link_rejects_a_bad_package(bad: str) -> None:
    with pytest.raises(ActionError):
        actions.link("https://example.com", package=bad)
