"""Tests for the progress module."""

from __future__ import annotations

from das_cli.progress import resolve_mode


def test_quiet_wins_over_verbose() -> None:
    assert resolve_mode(quiet=True, verbose=True, isatty=True) == ("silent", None)


def test_quiet_silences_progress_and_dlt() -> None:
    assert resolve_mode(quiet=True, verbose=False, isatty=True) == ("silent", None)
    assert resolve_mode(quiet=True, verbose=False, isatty=False) == ("silent", None)


def test_verbose_disables_rich_keeps_dlt_log() -> None:
    assert resolve_mode(quiet=False, verbose=True, isatty=True) == (None, "log")
    assert resolve_mode(quiet=False, verbose=True, isatty=False) == (None, "log")


def test_default_tty_uses_rich() -> None:
    assert resolve_mode(quiet=False, verbose=False, isatty=True) == ("rich", None)


def test_default_non_tty_uses_plain() -> None:
    assert resolve_mode(quiet=False, verbose=False, isatty=False) == ("plain", None)
