"""Running suites: plan the model calls, reserve them in the budget, call the model, score.

The model is any command that reads a prompt on stdin and prints an answer on stdout, for example
`claude -p --model {model}` or `llm -m {model}`. {model} in the command is replaced with the suite's
model. The command runs in the directory that eval-alarm was started from.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, TypedDict

from . import ledger, scorers
from .model import call_model
from .settings import Settings
from .suite import Case, Suite, SuiteError, fingerprint, load

Say = Callable[[str], None]


class Overrides(TypedDict, total=False):
    """What the command line sets in place of suite.json; None leaves a setting as it is."""

    command: str | None
    model: str | None
    runs: int | None


class RunSettings(Settings):
    """A suite's settings with the overrides applied, and the words that start the model."""

    argv: list[str]


class Read(TypedDict):
    """One model call: its score, or why it failed."""

    case: str
    run: int
    score: float | None
    error: str | None


class RunRecord(TypedDict):
    """One line of results.jsonl: everything one run of a suite found."""

    suite: str
    started: str
    model: str | None
    command: str | None
    runs: list[Read]
    case_means: dict[str, float | None]
    mean: float | None
    spread: float | None
    scored: int
    failed: int
    covers: dict[str, str]


class Plan(NamedTuple):
    """A suite that is ready to run."""

    suite: Suite
    settings: RunSettings
    covers: dict[str, str]

    @property
    def need(self) -> int:
        """The model calls that the run takes."""
        return len(self.suite["cases"]) * self.settings["runs"]

    def calls(self) -> Iterator[dict[str, object]]:
        """Yield a budget row for every call."""
        for case in self.suite["cases"]:
            for n in range(1, self.settings["runs"] + 1):
                yield {"suite": self.suite["name"], "case": case["name"], "run": n}


def _words(where: str, command: str, model: str | None) -> list[str]:
    """Split the command as a shell would, with the model's name filled in."""
    if not command.strip():
        raise SuiteError(f'{where}: no model command; set "command" in suite.json or pass --cmd')
    if "{model}" in command and not model:
        raise SuiteError(
            f"{where}: the command uses {{model}} but no model is set; "
            'set "model" in suite.json or pass --model'
        )
    try:
        words = shlex.split(command)
    except ValueError as error:
        raise SuiteError(f"{where}: the command cannot be parsed ({error})") from None
    return [word.replace("{model}", model or "") for word in words]


def resolve(suite: Suite, command: str | None, model: str | None, runs: int | None) -> RunSettings:
    """Apply the command line's overrides to a suite's settings."""
    settings = suite["settings"]
    command = command or settings["command"] or ""
    model = model or settings["model"]
    return {
        **settings,
        "command": command,
        "model": model,
        "runs": runs or settings["runs"],
        "argv": _words(f"suite {suite['dir']}", command, model),
    }


def _plan(suite: Suite, overrides: Overrides) -> Plan:
    """Read a suite once more, after its files are hashed.

    An edit saved while a run starts is then either sent to the model or seen as a change. In the
    other order the fingerprint could vouch for a text that was never sent.
    """
    covers = fingerprint(suite)
    suite = load(suite["dir"])
    settings = resolve(
        suite, overrides.get("command"), overrides.get("model"), overrides.get("runs")
    )
    return Plan(suite, settings, covers)


def _answers_folder(suite: Suite, started: datetime) -> Path:
    """Make a new folder for the answers of one run."""
    # The folder name alone is not unique (two projects can both have an evals/smoke), so a short
    # hash of the suite's real path keeps their answers apart.
    where = hashlib.sha256(os.fsencode(os.path.realpath(suite["dir"]))).hexdigest()[:8]
    parent = Path(ledger.state_dir(), "answers", f"{suite['name']}-{where}")
    stamp = started.strftime("%Y%m%dT%H%M%S%fZ")
    folder, again = parent / stamp, 1
    while folder.exists():  # a suite named twice in one command
        again += 1
        folder = parent / f"{stamp}-{again}"
    folder.mkdir(parents=True)
    return folder


def _keep(answer: str, path: Path, warn: Say) -> None:
    """Save an answer, so that a low score can be read instead of re-run.

    The run is worth more than the copy: when the disk is full, say, it goes on without.
    """
    try:
        path.write_text(answer, encoding="utf-8")
    except OSError as error:
        warn(f"{path} was not saved ({error.strerror}); the run goes on")


def _read_case(case: Case, settings: RunSettings, answers: Path, warn: Say) -> Iterator[Read]:
    """Send one case to the model as often as the suite asks, and score every answer."""
    for n in range(1, settings["runs"] + 1):
        answer, error = call_model(settings["argv"], case["prompt"], settings["timeout"])
        _keep(answer, answers / f"{case['name']}-r{n}.txt", warn)
        score = None if error else scorers.score(answer, case["expected"])
        yield {"case": case["name"], "run": n, "score": score, "error": error}


def _case_lines(reads: Sequence[Read], width: int) -> Iterator[str]:
    """Show the scores of one case in a line, and under it why any call failed."""
    shown = ("fail" if read["score"] is None else f"{read['score']:.2f}" for read in reads)
    yield f"  {reads[0]['case']:<{width}}  {'  '.join(shown)}"
    for read in reads:
        if read["error"]:
            yield f"  {'':<{width}}  run {read['run']} failed: {read['error']}"


def _mean(numbers: Sequence[float]) -> float | None:
    return round(sum(numbers) / len(numbers), 4) if numbers else None


def _spread(scores: Iterable[Sequence[float]]) -> float | None:
    """Tell how far repeat reads of one case disagree, averaged over the cases.

    A case read once shows no disagreement, so it is left out.
    """
    return _mean([max(of_case) - min(of_case) for of_case in scores if len(of_case) > 1])


def _run_suite(plan: Plan, answers: Path, started: datetime, say: Say, warn: Say) -> RunRecord:
    """Make every planned call, and return what they scored.

    A failed call is recorded with its reason and kept out of the mean and the spread: an outage is
    not a worse prompt.
    """
    suite, settings = plan.suite, plan.settings
    width = max(len(case["name"]) for case in suite["cases"])
    reads: list[Read] = []
    scores: dict[str, list[float]] = {}
    for case in suite["cases"]:
        of_case = list(_read_case(case, settings, answers, warn))
        for line in _case_lines(of_case, width):
            say(line)
        reads += of_case
        scores[case["name"]] = [read["score"] for read in of_case if read["score"] is not None]
    scored = [score for of_case in scores.values() for score in of_case]
    return {
        "suite": suite["name"],
        "started": started.isoformat(timespec="seconds"),
        "model": settings["model"],
        "command": settings["command"],
        "runs": reads,
        "case_means": {name: _mean(of_case) for name, of_case in scores.items()},
        "mean": _mean(scored),
        "spread": _spread(scores.values()),
        "scored": len(scored),
        "failed": len(reads) - len(scored),
        "covers": plan.covers,
    }


def _summary(record: RunRecord) -> str:
    mean, spread = (
        "none" if number is None else f"{number:.2f}"
        for number in (record["mean"], record["spread"])
    )
    failed = f", {record['failed']} failed" if record["failed"] else ""
    scored = f"{record['scored']} scored runs{failed}"
    return f"{record['suite']}: mean {mean}, spread {spread} over {scored}"


def _add_to_results(suite: Suite, record: RunRecord) -> None:
    """Append a run to the suite's results.

    Its calls are paid for, so a record that cannot be written is shown whole in the error.
    """
    results = ledger.results_path(suite["dir"])
    try:
        ledger.append_result(results, record)
    except OSError as error:
        raise SuiteError(
            f"{results} cannot be written ({error.strerror}), so the run was not recorded. "
            f"Its record: {json.dumps(record)}"
        ) from None


def _show(plans: Sequence[Plan], budget: int, now: datetime, say: Say) -> None:
    """Say what a run would take and whether it fits, without starting anything."""
    for plan in plans:
        cases, runs = len(plan.suite["cases"]), plan.settings["runs"]
        on = plan.settings["model"] or "the default model"
        say(f"{plan.suite['name']}: {cases} cases x {runs} runs = {plan.need} model calls on {on}")
    need = sum(plan.need for plan in plans)
    used = ledger.budget_used(ledger.budget_path(), now)
    say(f"budget: {used} used in the last 7 days + {need} planned = {used + need} of {budget}")
    if used + need > budget:
        raise ledger.OverBudget(used, need, budget)
    say("fits; nothing was started (dry run)")


def _takes_a_record(results: str) -> bool:
    """Tell whether a line can be added to a results file, or the file be made."""
    real = os.path.realpath(results)  # a link may keep the history in another folder
    if os.path.lexists(real):
        return os.path.isfile(real) and os.access(real, os.R_OK | os.W_OK)
    return os.access(os.path.dirname(real), os.W_OK | os.X_OK)


def _reserve(plans: Sequence[Plan], budget: int, now: datetime) -> tuple[list[Path], int]:
    """Make a folder for the answers to every plan, then reserve its calls.

    The reservation comes last: nothing is spent on a run that could not start or be recorded.
    """
    for plan in plans:
        results = ledger.results_path(plan.suite["dir"])
        if not _takes_a_record(results):
            raise SuiteError(f"{results} cannot be written, so the run could not be recorded")
    path = ledger.budget_path()
    need = sum(plan.need for plan in plans)
    used = ledger.budget_used(path, now)
    if used + need > budget:  # found before a folder is made, and before a list too big to hold
        raise ledger.OverBudget(used, need, budget)
    folders = [_answers_folder(plan.suite, now) for plan in plans]
    calls = [call for plan in plans for call in plan.calls()]
    return folders, ledger.reserve(path, calls, budget, now)


def run_all(  # noqa: PLR0913, PLR0917  (each is one choice of the command line)
    suites: Sequence[Suite],
    overrides: Overrides,
    budget: int,
    now: datetime,
    dry: bool,
    say: Say,
    warn: Say | None = None,
) -> list[RunRecord]:
    """Check the plan of every suite against the budget, then run them one after another.

    Nothing starts unless the whole plan fits, so the cap never cuts a run off half way. Warnings
    are said like the rest when nothing else takes them.
    """
    plans = [_plan(suite, overrides) for suite in suites]
    if dry:
        _show(plans, budget, now, say)
        return []
    folders, used = _reserve(plans, budget, now)
    records = []
    for plan, answers in zip(plans, folders):
        record = _run_suite(plan, answers, now, say, warn or say)
        _add_to_results(plan.suite, record)
        say(_summary(record))
        records.append(record)
    say(f"budget: {used} of {budget} model calls used in the last 7 days")
    return records
