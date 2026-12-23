"""eval-alarm: regression alarms for prompts, skills and agent instructions.

A suite is a folder of cases. `run` sends every case to a model command several times, scores each
answer with a deterministic check and appends the result to the suite's own history. `check` raises
an alarm when the latest run falls below that history, and `verify` fails when a file the suite
covers has changed since the last run that was scored.
"""

from __future__ import annotations

from .cli import main
from .version import __version__

__all__ = ["__version__", "main"]
