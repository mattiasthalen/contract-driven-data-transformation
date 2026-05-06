"""Live progress display for long-running pipelines.

See docs/superpowers/specs/2026-05-06-progress-bars-design.md.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal, Protocol, TypeVar

T = TypeVar("T")

Mode = Literal["rich", "plain", "silent"]


def resolve_mode(
    *, quiet: bool, verbose: bool, isatty: bool
) -> tuple[Mode | None, str | None]:
    if quiet:
        return "silent", None
    if verbose:
        return None, "log"
    return ("rich" if isatty else "plain"), None


class _Renderer(Protocol):
    def start(self, name: str) -> None: ...
    def tick(self, name: str, n: int) -> None: ...
    def done(self, name: str, n: int) -> None: ...
    def fail(self, name: str, n: int, exc: BaseException) -> None: ...
    def close(self) -> None: ...


class _SilentRenderer:
    def start(self, name: str) -> None: ...
    def tick(self, name: str, n: int) -> None: ...
    def done(self, name: str, n: int) -> None: ...
    def fail(self, name: str, n: int, exc: BaseException) -> None: ...
    def close(self) -> None: ...


@dataclass
class ProgressHandle:
    _renderer: _Renderer

    def wrap(self, name: str, it: Iterable[T]) -> Iterator[T]:
        self._renderer.start(name)
        n = 0
        try:
            for item in it:
                yield item
                n += 1
                self._renderer.tick(name, n)
            self._renderer.done(name, n)
        except BaseException as exc:
            self._renderer.fail(name, n, exc)
            raise

    def fail(self, name: str, exc: BaseException) -> None:
        """Mark a resource failed without iterating (for caller-driven failures)."""
        self._renderer.fail(name, 0, exc)


def _resource_names(
    resources: Sequence[str] | Mapping[str, int],
) -> list[str]:
    if isinstance(resources, Mapping):
        return list(resources.keys())
    return list(resources)


def _resource_totals(
    resources: Sequence[str] | Mapping[str, int],
) -> dict[str, int | None]:
    if isinstance(resources, Mapping):
        return dict(resources)
    return {name: None for name in resources}


@contextmanager
def progress(
    resources: Sequence[str] | Mapping[str, int],
    *,
    mode: Mode,
) -> Iterator[ProgressHandle]:
    """Open a progress display for a sequence of resources.

    `resources` may be a list of names (totals unknown — extract) or a mapping
    of name → row count (totals known — load).
    """
    renderer: _Renderer
    if mode == "silent":
        renderer = _SilentRenderer()
    else:
        # Rich and Plain renderers added in later tasks.
        raise NotImplementedError(f"mode={mode!r} not yet implemented")

    try:
        yield ProgressHandle(_renderer=renderer)
    finally:
        renderer.close()
