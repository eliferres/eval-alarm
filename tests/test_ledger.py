from __future__ import annotations

import errno
import json
import os
import resource
import subprocess
import sys
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from helpers import NOW, ROOT, FolderCase, write

from eval_alarm import ledger

DAY = timedelta(days=1)

# Two of these race for a budget of one. Each waits, after it has counted, until the other has
# counted too, for one second at most; and it dawdles after letting go of a lock by hand.
RACER = """
import datetime, fcntl, os, sys, time
from eval_alarm import ledger

path, counted = sys.argv[1:]
count, lock = ledger._used, fcntl.flock

def count_and_wait(file, now):
    used = count(file, now)
    open(os.path.join(counted, str(os.getpid())), "w").close()
    end = time.monotonic() + 1
    while len(os.listdir(counted)) < 2 and time.monotonic() < end:
        time.sleep(0.01)
    return used

def unlock_and_dawdle(file, operation):
    lock(file, operation)
    if operation == fcntl.LOCK_UN:
        time.sleep(0.5)

ledger._used, fcntl.flock = count_and_wait, unlock_and_dawdle
try:
    ledger.reserve(path, [{"run": 1}], 1, datetime.datetime.now(datetime.timezone.utc))
except ledger.OverBudget:
    sys.exit(1)
"""

WRITER = """
import sys
from eval_alarm import ledger

for n in range(40):
    ledger.append_result(sys.argv[1], {"writer": sys.argv[2], "n": n, "pad": "x" * 20000})
"""


@contextmanager
def files_that_end_at(size: int) -> Iterator[None]:
    """Let no file grow past a size, which cuts a write short as a full disk does."""
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


class TestBudget(FolderCase):
    def setUp(self) -> None:
        super().setUp()
        self.path = str(self.state / "budget.jsonl")

    def used(self, *dates: datetime | str, now: datetime = NOW) -> int:
        """Count the calls in a budget file with one line per date."""
        stamps = [date if isinstance(date, str) else date.isoformat() for date in dates]
        write(self.path, "".join(json.dumps({"ts": stamp}) + "\n" for stamp in stamps))
        return ledger.budget_used(self.path, now)

    def rows(self) -> list[dict[str, object]]:
        return [json.loads(line) for line in Path(self.path).read_text().splitlines()]

    def test_no_file_is_no_call(self) -> None:
        self.assertEqual(ledger.budget_used(self.path, NOW), 0)

    def test_the_week_is_rolling(self) -> None:
        self.assertEqual(self.used(NOW - 7 * DAY), 0)
        self.assertEqual(self.used(NOW - 7 * DAY + timedelta(seconds=1)), 1)
        self.assertEqual(self.used(NOW - 8 * DAY, NOW - 6 * DAY, NOW), 2)

    def test_a_date_counts_in_any_time_zone(self) -> None:
        there = timezone(timedelta(hours=14))
        self.assertEqual(self.used((NOW - 6 * DAY).astimezone(there)), 1)

    def test_calls_made_while_the_clock_was_behind_still_count(self) -> None:
        behind = NOW - 365 * DAY
        self.assertEqual(self.used(NOW - 30 * DAY, NOW - DAY, behind, behind, NOW), 4)

    def test_a_clock_set_back_frees_no_calls(self) -> None:
        self.assertEqual(self.used(NOW, NOW, now=NOW - 365 * DAY), 2)

    def test_calls_made_while_the_clock_was_ahead_hold_no_others(self) -> None:
        ahead = NOW + 365 * DAY
        self.assertEqual(self.used(ahead, NOW - 30 * DAY, NOW - 20 * DAY), 1)

    def test_a_line_that_says_no_time_does_not_count(self) -> None:
        rows = [
            '{"ts": "2026-',
            '{"ts": 5}',
            '{"run": 1}',
            "[1]",
            "[" * 200_000,
            "",
            '{"ts": "2026-10-02"}',
        ]
        write(self.path, "\n".join([*rows, json.dumps({"ts": NOW.isoformat()})]))
        self.assertEqual(ledger.budget_used(self.path, NOW), 1)

    def test_a_reservation_is_one_line_per_call(self) -> None:
        calls = [{"suite": "s", "case": "a", "run": n} for n in (1, 2)]
        self.assertEqual(ledger.reserve(self.path, calls, 2, NOW), 2)
        self.assertEqual(
            self.rows(), [{"ts": "2026-10-02T12:00:00+00:00", **call} for call in calls]
        )

    def test_a_plan_that_does_not_fit_records_nothing(self) -> None:
        ledger.reserve(self.path, [{"run": 1}], 2, NOW)
        with self.assertRaises(ledger.OverBudget) as caught:
            ledger.reserve(self.path, [{"run": 1}, {"run": 2}], 2, NOW)
        words = "the last 7 days used 1 of 2 model calls; this run needs 2, which would make 3"
        self.assertEqual(str(caught.exception), words)
        self.assertEqual(len(self.rows()), 1)

    def test_a_cut_off_line_does_not_swallow_the_next_reservation(self) -> None:
        write(self.path, '{"ts": "2026-10-02T11:00:00+00:00"}\n{"ts": "20')
        self.assertEqual(ledger.budget_used(self.path, NOW), 1)
        ledger.reserve(self.path, [{"run": 1}], 100, NOW)
        self.assertEqual(ledger.budget_used(self.path, NOW), 2)

    def test_a_reservation_the_disk_has_no_room_for_leaves_nothing_behind(self) -> None:
        ledger.reserve(self.path, [{"run": 1}], 100, NOW)
        before = self.rows()
        size = Path(self.path).stat().st_size
        calls = [{"run": n} for n in range(10)]
        with files_that_end_at(3 * size + 5), self.assertRaises(OSError) as caught:
            ledger.reserve(self.path, calls, 100, NOW)
        self.assertEqual(
            (caught.exception.errno, caught.exception.filename), (errno.EFBIG, self.path)
        )
        self.assertEqual(self.rows(), before)

    def test_two_runs_at_once_never_spend_past_the_cap(self) -> None:
        """The second cannot count until the first has written and let the lock go."""
        counted = self.root / "counted"
        counted.mkdir()
        command = [sys.executable, "-c", RACER, self.path, str(counted)]
        racers = [subprocess.Popen(command, cwd=ROOT) for _ in range(2)]
        self.assertEqual(sorted(racer.wait() for racer in racers), [0, 1])
        self.assertEqual(len(self.rows()), 1)


class TestResults(FolderCase):
    def setUp(self) -> None:
        super().setUp()
        self.path = str(self.root / "results.jsonl")

    def test_a_suite_that_was_never_run_has_none(self) -> None:
        self.assertEqual(ledger.read_results(self.path), ([], 0))

    def test_records_come_back_in_the_order_they_were_added(self) -> None:
        for mean in (0.5, 0.75):
            ledger.append_result(self.path, {"mean": mean})
        self.assertEqual(ledger.read_results(self.path), ([{"mean": 0.5}, {"mean": 0.75}], 0))

    def test_a_line_that_holds_no_record_is_counted_and_skipped(self) -> None:
        Path(self.path).write_bytes(
            b'{"mean": 1}\n\n{"mean": 0.\n\xff\n[1]\n{"mean": NaN}\n' + b"[" * 200_000 + b"\n"
        )
        self.assertEqual(ledger.read_results(self.path), ([{"mean": 1}], 5))

    def test_a_cut_off_line_does_not_swallow_the_next_record(self) -> None:
        write(self.path, '{"mean": 0.')
        ledger.append_result(self.path, {"mean": 0.5})
        self.assertEqual(ledger.read_results(self.path), ([{"mean": 0.5}], 1))

    def test_a_record_the_disk_has_no_room_for_leaves_the_file_as_it_was(self) -> None:
        text = '{"mean": 1}\n{"mean": 0.'
        write(self.path, text)
        with files_that_end_at(len(text) + 5), self.assertRaises(OSError):
            ledger.append_result(self.path, {"mean": 0.5})
        self.assertEqual(Path(self.path).read_text(encoding="utf-8"), text)

    def test_a_last_line_without_a_newline_is_whole(self) -> None:
        write(self.path, '{"mean": 1}')
        ledger.append_result(self.path, {"mean": 0.5})
        self.assertEqual(ledger.read_results(self.path), ([{"mean": 1}, {"mean": 0.5}], 0))

    def test_runs_that_end_at_once_never_mix_their_lines(self) -> None:
        command = [sys.executable, "-c", WRITER, self.path]
        writers = [subprocess.Popen([*command, name], cwd=ROOT) for name in "ab"]
        self.assertEqual([writer.wait() for writer in writers], [0, 0])
        rows, torn = ledger.read_results(self.path)
        self.assertEqual((len(rows), torn), (80, 0))

    def test_a_file_that_cannot_be_written_can_be_read(self) -> None:
        write(self.path, '{"mean": 1}\n').chmod(0o444)
        self.assertEqual(ledger.read_results(self.path), ([{"mean": 1}], 0))


class TestStateFolder(unittest.TestCase):
    def folder(self, **environment: str) -> str:
        with mock.patch.dict(os.environ, {"HOME": "/home/me", **environment}, clear=True):
            return ledger.state_dir()

    def test_where_the_state_goes(self) -> None:
        self.assertEqual(self.folder(), "/home/me/.local/state/eval-alarm")
        self.assertEqual(self.folder(XDG_STATE_HOME="/state"), "/state/eval-alarm")
        self.assertEqual(self.folder(XDG_STATE_HOME="/s", EVAL_ALARM_STATE_DIR="/own"), "/own")
        self.assertEqual(self.folder(EVAL_ALARM_STATE_DIR=""), "/home/me/.local/state/eval-alarm")


if __name__ == "__main__":
    unittest.main()
