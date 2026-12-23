"""Judging a suite's history: the alarm on its latest run, and whether its files were scored.

The baseline is the suite's own recent runs, never a fixed pass mark. A suite that has always scored
0.95 is held to 0.95, and one that has always scored 0.60 is not alarmed on every run for being
hard. Three comparisons against the earlier runs in the window:

  DROP   the latest mean is below the lowest earlier mean by more than
         drop_margin: a step down past anything seen recently.
  SLIDE  the latest mean is below the earlier average by more than
         slide_margin: a slow decline that never breaks the floor in one go.
  WIDER  the latest spread is above the highest earlier spread by more than
         spread_margin: the answers got less consistent even if the mean held.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any, TypedDict

from .settings import EPS, AlarmSettings
from .strictjson import is_integer, is_share
from .suite import Suite, fingerprint

if TYPE_CHECKING:
    from typing import TypeGuard

# The statuses that make a command exit 1.
FINDINGS = {"alarm", "incomplete", "stale", "never scored"}


class Record(TypedDict, total=False):
    """What check and verify read of a results line; one written by hand may leave some out."""

    mean: float | None
    spread: float | None
    failed: int
    covers: object


class CleanRecord(TypedDict):
    """A record whose mean stands for every planned call."""

    mean: float
    spread: float | None
    covers: object


class Verdict(TypedDict, total=False):
    """What check and verify both say of a suite; lines is for people and stays out of --json."""

    suite: str
    lines: list[str]
    status: str
    finding: bool
    skipped: int


class Judged(Verdict, total=False):
    """What check says, with the numbers behind it."""

    alarms: list[str]
    mean: float | None
    spread: float | None
    baseline_runs: int
    lowest: float
    highest: float
    average: float
    widest_spread: float


class Verified(Verdict, total=False):
    """What verify says, with the files behind it."""

    changed: list[str]
    added: list[str]
    removed: list[str]


def _is_record(row: dict[str, Any]) -> TypeGuard[Record]:
    failed = row.get("failed", 0)
    shares = (row.get("mean"), row.get("spread"))
    return (
        is_integer(failed)
        and failed >= 0
        and all(share is None or is_share(share) for share in shares)
    )


def usable(rows: Iterable[dict[str, Any]]) -> list[Record]:
    """Keep the rows whose numbers can be compared."""
    return [row for row in rows if _is_record(row)]


def clean(record: Record) -> TypeGuard[CleanRecord]:
    """Tell whether a run scored every planned call.

    Only clean runs form a baseline or vouch for the covered files: the mean of the calls that
    happened to succeed says little about the ones that did not.
    """
    return record.get("mean") is not None and not record.get("failed")


def _spreads(
    latest: CleanRecord, earlier: Sequence[CleanRecord], least: int
) -> tuple[float, float] | None:
    """Pair the latest spread with the widest earlier one; None when they cannot be compared.

    A spread baseline needs as many runs as the mean baseline. A suite that reads each case once has
    no spread, and never alarms on it.
    """
    spread = latest.get("spread")
    widths = [width for record in earlier if (width := record.get("spread")) is not None]
    if spread is None or len(widths) < least:
        return None
    return spread, max(widths)


def _compared(
    name: str, latest: CleanRecord, earlier: Sequence[CleanRecord], cfg: AlarmSettings
) -> Judged:
    """Hold the latest run against the lowest, the average and the widest of the earlier ones."""
    mean, n = latest["mean"], len(earlier)
    means = [record["mean"] for record in earlier]
    lowest, highest, average = min(means), max(means), sum(means) / n
    verdict: Judged = {"lowest": lowest, "highest": highest, "average": round(average, 4)}
    alarms = {}
    if mean < lowest - cfg["drop_margin"] - EPS:
        alarms["DROP"] = f"mean {mean:.2f}, lowest of last {n} was {lowest:.2f}"
    if mean < average - cfg["slide_margin"] - EPS:
        alarms["SLIDE"] = f"mean {mean:.2f}, average of last {n} was {average:.2f}"
    spreads = _spreads(latest, earlier, cfg["min_baseline"])
    if spreads:
        spread, widest = spreads
        verdict["widest_spread"] = widest
        if spread > widest + cfg["spread_margin"] + EPS:
            alarms["WIDER"] = f"spread {spread:.2f}, widest of last {n} was {widest:.2f}"
    verdict["alarms"] = list(alarms)
    if alarms:
        lines = [f"ALARM {name} {rule}: {numbers}" for rule, numbers in alarms.items()]
        return {**verdict, "status": "alarm", "lines": lines}
    span = f"last {n} runs: {lowest:.2f} to {highest:.2f}"
    return {**verdict, "status": "steady", "lines": [f"{name}: steady, mean {mean:.2f} ({span})"]}


def _incomplete(name: str, record: Record) -> str:
    failed, mean = record.get("failed", 0), record.get("mean")
    outcome = "nothing was scored" if mean is None else f"mean {mean:.2f} is not compared"
    return f"INCOMPLETE {name}: {failed} call{'' if failed == 1 else 's'} failed; {outcome}"


def _verdict(name: str, records: Sequence[Record], cfg: AlarmSettings) -> Judged:
    if not records:
        return {"status": "no runs", "lines": [f"{name}: no runs yet"]}
    latest = records[-1]
    earlier = [record for record in records[:-1] if clean(record)][-cfg["window"] :]
    numbers: Judged = {
        "mean": latest.get("mean"),
        "spread": latest.get("spread"),
        "baseline_runs": len(earlier),
    }
    if not clean(latest):
        # A finding of its own: the run cannot be compared, and a quiet exit would let it pass CI
        # as healthy.
        return {**numbers, "status": "incomplete", "lines": [_incomplete(name, latest)]}
    least = cfg["min_baseline"]
    if len(earlier) < least:
        building = f"baseline building ({len(earlier)} of {least} runs)"
        line = f"{name}: {building}, mean {latest['mean']:.2f}"
        return {**numbers, "status": "baseline building", "lines": [line]}
    return {**numbers, **_compared(name, latest, earlier, cfg)}


def judge(name: str, records: Sequence[Record], cfg: AlarmSettings) -> Judged:
    """Compare the latest run with the clean runs before it."""
    verdict = _verdict(name, records, cfg)
    return {"suite": name, "alarms": [], "finding": verdict["status"] in FINDINGS, **verdict}


def _scored_files(records: Sequence[Record]) -> dict[str, str] | None:
    """Find the fingerprint of the last run that scored every call."""
    vouching = (record.get("covers") for record in reversed(records) if clean(record))
    return next((covers for covers in vouching if isinstance(covers, dict)), None)


def verify(suite: Suite, records: Sequence[Record]) -> Verified:
    """Compare every covered file with the last run that scored every call."""
    name = suite["name"]
    rescore = f"re-score: eval-alarm run {shlex.quote(suite['dir'])}"
    verdict: Verified = {"suite": name, "changed": [], "added": [], "removed": []}
    then = _scored_files(records)
    if then is None:
        lines = [f"STALE {name}: no run has scored every call yet", rescore]
        return {**verdict, "status": "never scored", "lines": lines}
    now = fingerprint(suite, strict=False)

    def shown(paths: Iterable[str]) -> list[str]:
        """Spell covered paths as seen from the folder that the command runs in."""
        return sorted(os.path.normpath(os.path.join(suite["dir"], path)) for path in paths)

    verdict["changed"] = shown(path for path in now if path in then and now[path] != then[path])
    verdict["added"] = shown(now.keys() - then.keys())
    verdict["removed"] = shown(then.keys() - now.keys())
    lines = [
        *(f"STALE {name}: changed {path}" for path in verdict["changed"]),
        *(f"STALE {name}: added {path}" for path in verdict["added"]),
        *(f"STALE {name}: removed {path}" for path in verdict["removed"]),
    ]
    if lines:
        return {**verdict, "status": "stale", "lines": [*lines, rescore]}
    count = f"{len(now)} covered file{'' if len(now) == 1 else 's'}"
    return {**verdict, "status": "current", "lines": [f"{name}: current ({count} unchanged)"]}
