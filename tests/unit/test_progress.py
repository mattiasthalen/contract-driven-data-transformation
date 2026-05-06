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


from das_cli.progress import progress


def test_silent_progress_is_passthrough() -> None:
    items = [1, 2, 3, 4, 5]
    with progress(["a"], mode="silent") as h:
        out = list(h.wrap("a", iter(items)))
    assert out == items


def test_silent_progress_handles_multiple_resources() -> None:
    with progress(["a", "b"], mode="silent") as h:
        a = list(h.wrap("a", iter([1, 2])))
        b = list(h.wrap("b", iter([3, 4, 5])))
    assert a == [1, 2]
    assert b == [3, 4, 5]


def test_silent_progress_accepts_total_mapping() -> None:
    """Mapping form (used by load) should also work in silent mode."""
    with progress({"a": 100, "b": 50}, mode="silent") as h:
        out = list(h.wrap("a", iter([1, 2, 3])))
    assert out == [1, 2, 3]


def test_silent_wrap_propagates_exceptions() -> None:
    def boom() -> object:
        yield 1
        raise RuntimeError("fail")

    with progress(["a"], mode="silent") as h:
        gen = h.wrap("a", boom())
        assert next(gen) == 1
        try:
            next(gen)
        except RuntimeError as e:
            assert str(e) == "fail"
        else:
            raise AssertionError("expected RuntimeError")
