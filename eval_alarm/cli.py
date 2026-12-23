"""The eval-alarm command: run, check and verify.

Exit codes: 0 clean, 1 findings (an alarm, a stale suite, a failed call or a run refused by the
budget), 2 usage or configuration error, and 128 plus the signal's number when a signal stopped it:
129 for a closed terminal, 130 for Ctrl-C, 143 for SIGTERM.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import NoReturn, TextIO

from . import ledger, runner
from .alarm import FINDINGS, Judged, Verified, judge, usable, verify
from .model import Stopped
from .suite import Suite, SuiteError, load, margin_warnings
from .version import __version__

PROG = "eval-alarm"
STOP_SIGNALS = {signal.SIGHUP: "hung up", signal.SIGTERM: "terminated"}


class UsageError(Exception):
    """An option that cannot be used, or an output that cannot be written: exit 2."""


def _plain(text: str) -> str:
    """Show control characters as escapes.

    A folder's name or a model's message then cannot end its line or change the terminal.
    """
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in text)


def _print(line: str, stream: TextIO | None) -> OSError | None:
    """Print a line at once; return the error when it could not be written."""
    if stream is None:  # closed before the command started, as >&- does
        return None
    encoding = stream.encoding or "utf-8"
    shown = _plain(line).encode(encoding, "backslashreplace").decode(encoding)
    try:
        print(shown, file=stream, flush=True)
    except OSError as error:
        # The rest goes nowhere, for what Python still holds would fail again when it exits.
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
        return error
    return None


def _complain(message: str) -> None:
    _print(f"{PROG}: {message}", sys.stderr)


def _warn(message: str) -> None:
    _complain(f"warning: {message}")


class _Output:
    """Standard output, which may stop being read while a run that costs money goes on."""

    def __init__(self) -> None:
        self._error: OSError | None = None

    def say(self, line: str) -> None:
        """Print a line, or remember why it could not be written and let the run go on."""
        self._error = _print(line, sys.stdout) or self._error

    def check(self) -> None:
        """Raise UsageError if anything that was said could not be written."""
        if self._error:
            raise UsageError(f"cannot write the output: {self._error.strerror}")


def _load(folder: str, runs: int | None = None) -> Suite:
    """Load a suite and warn of the margins too fine for the reads this command will make."""
    suite = load(folder)
    warnings = suite["warnings"]
    if runs:
        alarm, cases = suite["settings"]["alarm"], len(suite["cases"])
        warnings = margin_warnings(suite["name"], alarm, cases, runs)
    for warning in warnings:
        _warn(warning)
    return suite


def _budget(given: str | None) -> int:
    text = given if given is not None else os.environ.get("EVAL_ALARM_BUDGET")
    if text is None:
        return ledger.DEFAULT_BUDGET
    try:
        budget = int(text)
    except ValueError:
        budget = -1
    if budget < 0:
        raise UsageError(f"budget {text!r} is not a whole number of 0 or more")
    return budget


def _run(args: argparse.Namespace, output: _Output) -> int:
    budget = _budget(args.budget)
    suites = [_load(folder, args.runs) for folder in args.suites]
    overrides: runner.Overrides = {"command": args.cmd, "model": args.model, "runs": args.runs}
    now = datetime.now(timezone.utc)
    try:
        records = runner.run_all(suites, overrides, budget, now, args.dry, output.say, _warn)
    except ledger.OverBudget as error:
        _complain(f"refused: {error}")
        return 1
    return 1 if any(record["failed"] for record in records) else 0


def _review(suite: Suite, command: str) -> Judged | Verified:
    """Judge or verify one suite, and count the lines of its history that could not be read."""
    rows, torn = ledger.read_results(ledger.results_path(suite["dir"]))
    records = usable(rows)
    skipped = torn + len(rows) - len(records)
    verdict: Judged | Verified
    if command == "check":
        verdict = judge(suite["name"], records, suite["settings"]["alarm"])
    else:
        verdict = verify(suite, records)
    if skipped:
        note = f"{skipped} unreadable line(s) in results.jsonl skipped"
        verdict["lines"].append(f"{suite['name']}: {note}")
    verdict["skipped"] = skipped
    verdict["finding"] = verdict["status"] in FINDINGS
    return verdict


def _lines(verdicts: Sequence[Judged | Verified], as_json: bool) -> list[str]:
    if not as_json:
        return [line for verdict in verdicts for line in verdict["lines"]]
    shown = [{key: value for key, value in v.items() if key != "lines"} for v in verdicts]
    return json.dumps(shown, indent=2).split("\n")


def _report(args: argparse.Namespace, output: _Output) -> int:
    """Print one verdict per suite, and return 1 when any of them is a finding."""
    verdicts = [_review(_load(folder), args.command) for folder in args.suites]
    for line in _lines(verdicts, args.json):
        output.say(line)
    return 1 if any(verdict["finding"] for verdict in verdicts) else 0


def _positive(text: str) -> int:
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number of 1 or more")
    return number


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        """Report bad usage in one line on stderr and exit 2."""
        _complain(f"{message} (see --help)")
        sys.exit(2)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line; None means the arguments of this process."""
    description = "Regression alarms for prompts, skills and agent instructions."
    parser = _Parser(prog=PROG, description=description)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(
        dest="command", metavar="{run,check,verify}", required=True, parser_class=_Parser
    )
    folders = _Parser(add_help=False)
    folders.add_argument("suites", nargs="+", metavar="SUITE", help="suite folder")

    run = commands.add_parser(
        "run", parents=[folders], help="score suites by sending each case to the model N times"
    )
    run.set_defaults(action=_run)
    run.add_argument("--cmd", help="model command reading the prompt on stdin; {model} is replaced")
    run.add_argument("--model", help="model name substituted for {model}")
    run.add_argument("--runs", type=_positive, help="runs per case (default: the suite's, else 3)")
    run.add_argument(
        "--budget",
        help="model calls allowed per rolling 7 days "
        f"(default: EVAL_ALARM_BUDGET, else {ledger.DEFAULT_BUDGET})",
    )
    run.add_argument(
        "--dry", action="store_true", help="print the plan and the budget arithmetic, start nothing"
    )
    for name, purpose in (
        ("check", "alarm when the latest run fell or widened against the suite's history"),
        ("verify", "fail when a covered file changed since the suite's last scored run"),
    ):
        review = commands.add_parser(name, parents=[folders], help=purpose)
        review.set_defaults(action=_report)
        review.add_argument("--json", action="store_true", help="print the verdicts as JSON")
    return parser.parse_args(argv)


def _stop(signum: int, _frame: object) -> NoReturn:
    for each in STOP_SIGNALS:  # a closed terminal can send two, and the first is being dealt with
        signal.signal(each, signal.SIG_IGN)
    raise Stopped(signal.Signals(signum))


def _catch_signals() -> None:
    """Turn a signal to stop into an exception, so that a model call in flight is killed first."""
    for signum in STOP_SIGNALS:
        if signal.getsignal(signum) is not signal.SIG_IGN:  # nohup has a hangup ignored
            signal.signal(signum, _stop)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command and return its exit code."""
    args = parse_args(argv)
    output = _Output()
    try:
        _catch_signals()
        code: int = args.action(args, output)
        output.check()
        return code
    except (SuiteError, UsageError) as error:
        why, code = str(error), 2
    except OSError as error:
        why, code = f"{error.filename or 'a file'}: {error.strerror}", 2
    except KeyboardInterrupt:
        why, code = "interrupted", 128 + signal.SIGINT
    except Stopped as stop:
        why, code = STOP_SIGNALS[stop.signum], 128 + stop.signum
    except Exception as error:  # a bug must still end in one line and exit 2, never a traceback
        why, code = f"internal error: {type(error).__name__}: {error}", 2
    _complain(why)
    return code
