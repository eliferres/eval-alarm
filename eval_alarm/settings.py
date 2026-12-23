"""The settings suite.json may hold: their defaults, and what each value has to be."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import partial
from typing import Any, NamedTuple, TypedDict, cast

from .strictjson import is_integer, is_share

# poll() takes its wait as a 32-bit count of milliseconds, so no model can be given longer.
LONGEST_TIMEOUT = (2**31 - 1) // 1000
# The slack in every comparison with a margin. Scores are rounded to four places, and so are the
# numbers made of them, which leaves a stored mean up to 1e-4 off and a stored spread, made of
# differences between two scores, up to 1.5e-4. Two of either are compared.
EPS = 3e-4


class SuiteError(Exception):
    """A suite that cannot run as written; the message names the problem."""


class AlarmSettings(TypedDict):
    """How many earlier runs form the baseline, and how far from it a run may stray."""

    window: int
    min_baseline: int
    drop_margin: float
    slide_margin: float
    spread_margin: float


class Settings(TypedDict):
    """Every setting of a suite, those that suite.json leaves out included."""

    command: str | None
    model: str | None
    runs: int
    timeout: int
    prompt: str | None
    covers: list[str] | None
    alarm: AlarmSettings


# Three runs read every case more than once, so that a run has a spread to watch. The README
# explains the alarm numbers.
DEFAULTS: Settings = {
    "command": None,
    "model": None,
    "runs": 3,
    "timeout": 300,
    "prompt": None,
    "covers": None,
    "alarm": {
        "window": 5,
        "min_baseline": 3,
        "drop_margin": 0.05,
        "slide_margin": 0.10,
        "spread_margin": 0.10,
    },
}


def _is_text(value: object) -> bool:
    return value is None or (isinstance(value, str) and bool(value.strip()))


def _is_whole(value: object, most: float = float("inf")) -> bool:
    return is_integer(value) and 1 <= value <= most


def _is_paths(value: object) -> bool:
    return value is None or (
        isinstance(value, list) and all(isinstance(path, str) and path for path in value)
    )


class _Rule(NamedTuple):
    """What a setting's value has to be, as a test and in the words of the refusal."""

    allows: Callable[[object], bool]
    wanted: str


_TEXT = _Rule(_is_text, "a non-empty string")
_RULES = {
    "command": _TEXT,
    "model": _TEXT,
    "prompt": _TEXT,
    "runs": _Rule(_is_whole, "a whole number, 1 or more"),
    "timeout": _Rule(
        partial(_is_whole, most=LONGEST_TIMEOUT),
        f"a whole number of seconds, {LONGEST_TIMEOUT} at most",
    ),
    "covers": _Rule(_is_paths, "a list of paths"),
}


def refuse_unknown(what: str, given: Iterable[str], known: Iterable[str]) -> None:
    """Raise ValueError naming the keys that nothing reads: a misspelled one changes nothing."""
    unknown = sorted(set(given) - set(known))
    if unknown:
        raise ValueError(f"unknown {what} {', '.join(unknown)}")


def _checked_alarm(given: dict[str, Any]) -> AlarmSettings:
    defaults = DEFAULTS["alarm"]
    refuse_unknown("alarm setting", given, defaults)
    alarm = {**defaults, **given}
    window, least = alarm["window"], alarm["min_baseline"]
    if not (_is_whole(window) and _is_whole(least) and least <= window):
        raise ValueError(
            "alarm window and min_baseline must be whole numbers, min_baseline not above window"
        )
    for key in ("drop_margin", "slide_margin", "spread_margin"):
        if not is_share(alarm[key]):
            raise ValueError(f"alarm {key} must be a number from 0 to 1")
    return cast("AlarmSettings", alarm)


def checked(given: object) -> Settings:
    """Fill in what suite.json leaves out; ValueError names a setting that cannot be used."""
    if not isinstance(given, dict):
        raise ValueError("it is not a JSON object")
    refuse_unknown("setting", given, {*DEFAULTS, "description"})
    alarm = given.get("alarm", {})
    if not isinstance(alarm, dict):
        raise ValueError("alarm must be an object")
    settings = {**DEFAULTS, **given}
    for key, rule in _RULES.items():
        if not rule.allows(settings[key]):
            raise ValueError(f"{key} must be {rule.wanted}")
    return cast("Settings", {**settings, "alarm": _checked_alarm(alarm)})
