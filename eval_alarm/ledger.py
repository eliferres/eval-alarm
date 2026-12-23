"""The two files that only ever grow: the budget of model calls and each suite's results.

The budget is per machine, for it counts model calls that you pay for. The results are per suite and
live beside it, so the history that a suite is judged against can be committed and read by CI.

Both hold one JSON object per line and are written under an exclusive lock on the file itself. The
budget needs it most: two runs started at once must not both read "40 of 100 used" and together
spend past the cap, so the count and the reservation happen inside one lock.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, NamedTuple, TextIO

from .strictjson import parse

WEEK = timedelta(days=7)
DEFAULT_BUDGET = 100


def state_dir() -> str:
    """Return the folder of this machine's state: the budget and every answer kept."""
    explicit = os.environ.get("EVAL_ALARM_STATE_DIR")
    if explicit:
        return explicit
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "eval-alarm")


def budget_path() -> str:
    """Return the file that holds one line per model call reserved on this machine."""
    return os.path.join(state_dir(), "budget.jsonl")


def results_path(folder: str) -> str:
    """Return the file that holds one line per run of the suite in a folder."""
    return os.path.join(folder, "results.jsonl")


class OverBudget(Exception):
    """A plan that does not fit in what is left of the budget."""

    def __init__(self, used: int, need: int, budget: int) -> None:
        super().__init__(
            f"the last 7 days used {used} of {budget} model calls; "
            f"this run needs {need}, which would make {used + need}"
        )


@contextmanager
def _locked(path: str, *, write: bool) -> Iterator[TextIO]:
    """Open a ledger under a lock: shared for a read, so that a read-only checkout can be checked.

    The lock goes when the file closes, which is after every line is written.
    """
    if write:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    # A bad byte is read as U+FFFD. JSON takes that inside a string only, so anywhere else the line
    # is skipped like any other torn one.
    with open(path, "a+" if write else "r", encoding="utf-8", errors="replace") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            yield file
        except OSError as error:
            error.filename = path  # a lock or a write that fails does not say on which file
            raise


def _append(file: TextIO, rows: Iterable[Mapping[str, object]]) -> None:
    """Add one line per row, or none when the disk is too full for all of them.

    A write that was cut off leaves no newline at the end of the file, and the next row would join
    the fragment and be lost with it. The fragment is closed first, and stays behind as one
    unreadable line that readers report.
    """
    descriptor = file.fileno()
    size = os.fstat(descriptor).st_size
    lines = "".join(json.dumps(row) + "\n" for row in rows)
    if size and os.pread(descriptor, 1, size - 1) != b"\n":
        lines = "\n" + lines
    left = lines.encode()
    try:
        while left:  # not through the file's buffer, which writes its rest once more on closing
            left = left[os.write(descriptor, left) :]
    except BaseException:
        os.ftruncate(descriptor, size)
        raise


def _object(line: str) -> dict[str, Any] | None:
    """Read the JSON object on a line; None for a torn line or one broken by hand."""
    try:
        row = parse(line)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def _age(line: str, now: datetime) -> timedelta | None:
    """Tell how long ago a budget line was written; None when it does not say."""
    row = _object(line) or {}
    try:
        return now - datetime.fromisoformat(row["ts"])
    except (KeyError, TypeError, ValueError):
        return None


def _used(file: TextIO, now: datetime) -> int:
    """Count the calls of the last seven days in a budget file.

    A clock can be wrong, but lines are only ever added at the end. One that comes after a call of
    this week is therefore from this week too, whatever its date says. One dated in the future
    counts as well: the cap errs on the side of spending less.
    """
    file.seek(0)
    used, this_week = 0, False
    for age in (_age(line, now) for line in file):
        if age is not None:
            this_week = this_week or timedelta(0) <= age < WEEK
            used += this_week or age < timedelta(0)
    return used


def budget_used(path: str, now: datetime) -> int:
    """Count the model calls recorded in the seven days before now."""
    if not os.path.exists(path):
        return 0
    with _locked(path, write=False) as file:
        return _used(file, now)


def reserve(path: str, calls: Sequence[Mapping[str, object]], budget: int, now: datetime) -> int:
    """Record every planned call before the first one starts, and return how many are then used.

    A plan that does not fit raises OverBudget and records nothing. A call that later fails or is
    cut short still counts.
    """
    with _locked(path, write=True) as file:
        used = _used(file, now)
        if used + len(calls) > budget:
            raise OverBudget(used, len(calls), budget)
        ts = now.isoformat(timespec="seconds")
        _append(file, ({"ts": ts, **call} for call in calls))
        return used + len(calls)


def append_result(path: str, record: Mapping[str, object]) -> None:
    """Add the record of one run to a suite's results."""
    with _locked(path, write=True) as file:
        _append(file, [record])


class Results(NamedTuple):
    """What a results file holds: its rows, oldest first, and how many lines are no row."""

    rows: list[dict[str, Any]]
    torn: int


def read_results(path: str) -> Results:
    """Read a suite's results; a suite that was never run has none."""
    if not os.path.exists(path):
        return Results([], 0)
    with _locked(path, write=False) as file:
        lines = [line for line in file if line.strip()]
    rows = [row for row in map(_object, lines) if row is not None]
    return Results(rows, len(lines) - len(rows))
