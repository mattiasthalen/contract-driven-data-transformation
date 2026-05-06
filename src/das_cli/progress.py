"""Live progress display for long-running pipelines.

See docs/superpowers/specs/2026-05-06-progress-bars-design.md.
"""

from __future__ import annotations

from typing import Literal

Mode = Literal["rich", "plain", "silent"]


def resolve_mode(
    *, quiet: bool, verbose: bool, isatty: bool
) -> tuple[Mode | None, str | None]:
    """Resolve (progress_mode, dlt_progress) from CLI flags + TTY status.

    Returns (mode, dlt_progress) where:
    - mode is "silent"|"rich"|"plain"|None — None means "no Rich progress at all"
      (verbose mode falls into this; dlt's own log output takes over).
    - dlt_progress is the value to pass to dlt.pipeline(progress=...).
    """
    if quiet:
        return "silent", None
    if verbose:
        return None, "log"
    return ("rich" if isatty else "plain"), None
