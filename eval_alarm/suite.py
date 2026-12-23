"""Loading a suite folder.

A suite is a folder:

  suite.json                 settings, all optional (see DEFAULTS)
  cases/<name>/prompt.md     the text sent to the model
  cases/<name>/expected.json the scorer and its settings
  results.jsonl              written by `eval-alarm run`, one line per run

Paths inside suite.json resolve against the suite folder, so a suite reads the same whatever
directory the command is started from.
"""

from __future__ import annotations

import errno
import os
import re
import stat
from typing import Any, TypedDict

from . import scorers
from .covers import SKIPPED_FOLDERS, Covered, fingerprint
from .settings import DEFAULTS, EPS, AlarmSettings, Settings, SuiteError, checked
from .strictjson import parse

__all__ = ["DEFAULTS", "Case", "Suite", "SuiteError", "fingerprint", "load", "margin_warnings"]

CASE_PLACEHOLDER = "{{case}}"
CASE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class Case(TypedDict):
    """One case: the text to send, with the template around it, and how to score the answer."""

    name: str
    prompt: str
    expected: dict[str, Any]


class Suite(Covered):
    """A suite as loaded and checked, with its cases in name order."""

    name: str
    settings: Settings
    cases: list[Case]
    warnings: list[str]


def _read(path: str) -> str:
    """Read a UTF-8 file as it is, line ends included."""
    if stat.S_ISFIFO(os.stat(path).st_mode):  # opening one waits until something writes to it
        raise OSError(errno.EINVAL, "Is a named pipe")
    with open(path, encoding="utf-8", newline="") as file:
        return file.read()


def _read_json(path: str) -> Any:
    try:
        return parse(_read(path))
    except OSError as error:
        raise SuiteError(f"{path} cannot be read ({error.strerror})") from None
    except ValueError as error:
        raise SuiteError(f"{path} is not valid JSON ({error})") from None


def _read_text(path: str, unreadable: str, garbled: str) -> str:
    """Read a text; the two messages say what is wrong when it cannot be read as UTF-8."""
    try:
        return _read(path)
    except UnicodeDecodeError:
        raise SuiteError(garbled) from None
    except (OSError, ValueError):  # a NUL character in the path is a ValueError
        raise SuiteError(unreadable) from None


def _settings(config: str) -> Settings:
    # A link to a file that is gone still counts as a suite.json, one that cannot be read.
    given = _read_json(config) if os.path.lexists(config) else {}
    try:
        return checked(given)
    except ValueError as error:
        raise SuiteError(f"{config}: {error}") from None


def _template(folder: str, prompt: str) -> str:
    """Read the template that goes around every case.

    One without the placeholder would send the same text for every case, and the cases would
    silently stop being tested.
    """
    named = f"{os.path.join(folder, 'suite.json')}: prompt {prompt}"
    path = os.path.join(folder, prompt)
    template = _read_text(path, f"{named} cannot be read", f"{named} is not UTF-8 text")
    if CASE_PLACEHOLDER not in template:
        raise SuiteError(f"{named} has no {CASE_PLACEHOLDER} placeholder")
    return template


def _case(folder: str, name: str, template: str) -> Case:
    if not CASE_NAME.fullmatch(name):
        raise SuiteError(f"case folder {folder} needs a plain name (letters, digits, . _ -)")
    if name in SKIPPED_FOLDERS:
        raise SuiteError(f"case folder {folder} needs another name: no {name} folder is covered")
    text = _read_text(
        os.path.join(folder, "prompt.md"),
        f"case {folder} has no readable prompt.md",
        f"case {folder}: prompt.md is not UTF-8 text",
    )
    path = os.path.join(folder, "expected.json")
    expected = _read_json(path)
    try:
        scorers.validate(expected)
    except ValueError as error:
        raise SuiteError(f"{path}: {error}") from None
    return {"name": name, "prompt": template.replace(CASE_PLACEHOLDER, text), "expected": expected}


def _cases(folder: str, template: str) -> list[Case]:
    parent = os.path.join(folder, "cases")
    entries = sorted(os.listdir(parent)) if os.path.isdir(parent) else []
    folders = [(os.path.join(parent, name), name) for name in entries]
    cases = [_case(path, name, template) for path, name in folders if os.path.isdir(path)]
    if not cases:
        raise SuiteError(f"suite {folder} has no cases (expected {parent}/<name>/)")
    return cases


def _covers(folder: str, settings: Settings) -> list[str]:
    """List what the suite covers: what it names, else its template, and always its own files.

    The cases and the settings are part of what a score means, so an edit to either calls for a
    re-score, whatever else is covered.
    """
    covers = settings["covers"]
    if covers is None:
        covers = [settings["prompt"]] if settings["prompt"] else []
    own = [name for name in ("cases", "suite.json") if os.path.exists(os.path.join(folder, name))]
    return covers + [name for name in own if name not in covers]


def load(folder: str) -> Suite:
    """Read a suite folder; SuiteError names the first thing in it that cannot be used."""
    folder = os.path.normpath(folder)
    if not os.path.isdir(folder):
        raise SuiteError(f"suite {folder} is not a folder")
    name = os.path.basename(os.path.abspath(folder))
    settings = _settings(os.path.join(folder, "suite.json"))
    prompt = settings["prompt"]
    cases = _cases(folder, _template(folder, prompt) if prompt else CASE_PLACEHOLDER)
    return {
        "name": name,
        "dir": folder,
        "settings": settings,
        "cases": cases,
        "covers": _covers(folder, settings),
        "warnings": margin_warnings(name, settings["alarm"], len(cases), settings["runs"]),
    }


def margin_warnings(name: str, alarm: AlarmSettings, cases: int, runs: int) -> list[str]:
    """Warn of every margin finer than one answer, which lets one unlucky answer raise the alarm.

    One wrong answer moves the mean by 1/(cases x runs). When each case is read more than once, it
    also moves the spread of its case by up to 1, which is 1/cases of the suite's spread.
    """
    answer = ("one answer's weight on the mean", cases * runs)
    case = ("one case's weight on the spread", cases)
    margins = [
        ("drop_margin", alarm["drop_margin"], "DROP", *answer),
        ("slide_margin", alarm["slide_margin"], "SLIDE", *answer),
    ]
    if runs > 1:
        margins.append(("spread_margin", alarm["spread_margin"], "WIDER", *case))
    return [
        f"{name}: {key} {margin:.2f} is below {weight} (1/{n} = {1 / n:.2f}), "
        f"so one wrong answer can raise {rule}"
        for key, margin, rule, weight, n in margins
        if margin < 1 / n - EPS
    ]
