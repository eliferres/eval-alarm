r"""Deterministic scorers: each turns one model answer into a score from 0 to 1.

A case's expected.json names its scorer and that scorer's settings:

  exact     {"scorer": "exact", "expected": "positive"}
            1 when the trimmed answer equals the expected string (or any one
            of a list of them), else 0.
  contains  {"scorer": "contains", "expected": ["refund", "apolog"]}
            the share of expected strings that appear in the answer.
  regex     {"scorer": "regex", "patterns": ["VERDICT: (PASS|FAIL)$"],
             "must_not": ["as an AI"]}
            the share of checks that pass: each pattern must be found in the
            trimmed answer, each must_not pattern must not. ^ and $ anchor
            the whole answer, so the example needs the verdict on the last
            line; start a pattern with (?m) to anchor per line instead.
  json      {"scorer": "json", "shape": {"label": "string"},
             "fields": {"label": "negative"}}
            0 when the answer is not JSON (a single fenced json block is
            unwrapped first); otherwise the share of checks that pass: each
            shape key present with that type, each field equal to its value.
            With neither, any valid JSON scores 1. Values compare strictly:
            true is not 1, though 1 and 1.0 are the same number.

exact, contains and regex accept "ignore_case": true. Every case may hold a "description", which is
for people. Any other key is refused, for a misspelled one would leave its check out.

Partial credit is deliberate: an answer that fails one check of four loses a quarter of its score
and not all of it, so the alarm sees a slide before a collapse.

A scorer is one function. It checks its settings, raising ValueError to name a problem, and returns
the function that grades an answer.
"""

from __future__ import annotations

import re
import string
from collections.abc import Callable
from typing import Any, NamedTuple

from .settings import refuse_unknown
from .strictjson import is_integer, is_number, parse, same

Expected = dict[str, Any]
Grade = Callable[[str], float]

TYPES: dict[str, Callable[[object], bool]] = {
    "string": lambda value: isinstance(value, str),
    "number": is_number,
    "integer": is_integer,
    "boolean": lambda value: isinstance(value, bool),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
    "null": lambda value: value is None,
}
# What an answer could be: nothing, a few short texts, and every ASCII sign with some others, on
# thousands of short lines and then on a long one. A pattern found in all of it is found anywhere.
SIGNS = f"\u00e9\t\r{string.printable.strip()}\u2014\u4e00\U0001f600" * 50
MATCH_PROBES = ("", "hello", "VERDICT: PASS", "x", "\n".join(SIGNS) + "\n" + " ".join(SIGNS))
# An escape in a pattern. One with a number stands for a single character.
ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U(000[0-9a-fA-F]{5})|.)", re.DOTALL)
FENCE = re.compile(r"```(?:json)?[ \t\r]*\n(.*)\n```", re.DOTALL)


def _strings(expected: Expected, key: str) -> list[str]:
    value = expected.get(key, [])
    strings = [value] if isinstance(value, str) else value
    if not isinstance(strings, list) or not all(isinstance(text, str) for text in strings):
        raise ValueError(f"{key} must be a string or a list of strings")
    return strings


def _wanted(expected: Expected) -> list[str]:
    strings = _strings(expected, "expected")
    if not strings:
        raise ValueError("expected is empty, so nothing would be scored")
    return strings


def _ignores_case(expected: Expected) -> bool:
    flag = expected.get("ignore_case", False)
    if not isinstance(flag, bool):
        raise ValueError("ignore_case must be true or false")
    return flag


def _fold(expected: Expected) -> Callable[[str], str]:
    return str.casefold if _ignores_case(expected) else str


def _exact(expected: Expected) -> Grade:
    wanted, fold = _wanted(expected), _fold(expected)
    accepted = {fold(text.strip()) for text in wanted}
    return lambda answer: float(fold(answer.strip()) in accepted)


def _contains(expected: Expected) -> Grade:
    wanted = _wanted(expected)
    if "" in wanted:
        raise ValueError("expected holds an empty string, which every answer contains")
    fold = _fold(expected)
    folded = [fold(text) for text in wanted]

    def grade(answer: str) -> float:
        got = fold(answer)
        return sum(text in got for text in folded) / len(folded)

    return grade


def _own_text(pattern: str) -> str:
    """Read a pattern as if it were an answer, with every escape as a character or a space."""
    return ESCAPE.sub(
        lambda found: chr(int(found[found.lastindex], 16)) if found.lastindex else " ", pattern
    )


def _pattern(key: str, text: str, flags: int) -> re.Pattern[str]:
    try:
        pattern = re.compile(text, flags)
    except (re.error, OverflowError, RecursionError) as error:
        raise ValueError(f"{key} pattern {text!r} does not compile ({error})") from None
    # A pattern that rejects a word or a sign is not found in its own text, where that one stands.
    if all(pattern.search(probe) for probe in (_own_text(text), *MATCH_PROBES)):
        # One that matches only the empty answer, such as ^\s*$ for "not blank", is useful.
        raise ValueError(
            f"{key} pattern {text!r} matches any answer that was tried, an empty one included, "
            "so it seems to test nothing"
        )
    return pattern


def _regex(expected: Expected) -> Grade:
    flags = re.IGNORECASE if _ignores_case(expected) else 0
    must = [_pattern("patterns", text, flags) for text in _strings(expected, "patterns")]
    must_not = [_pattern("must_not", text, flags) for text in _strings(expected, "must_not")]
    checks = len(must) + len(must_not)
    if not checks:
        raise ValueError("patterns and must_not are both empty, so nothing would be scored")

    def grade(answer: str) -> float:
        text = answer.strip()
        found = sum(bool(pattern.search(text)) for pattern in must)
        absent = sum(not pattern.search(text) for pattern in must_not)
        return (found + absent) / checks

    return grade


def _json(expected: Expected) -> Grade:
    shape, fields = expected.get("shape", {}), expected.get("fields", {})
    if not isinstance(shape, dict) or not all(
        isinstance(kind, str) and kind in TYPES for kind in shape.values()
    ):
        raise ValueError(f"shape must map keys to one of {', '.join(TYPES)}")
    if not isinstance(fields, dict):
        raise ValueError("fields must be an object of expected values")
    checks = len(shape) + len(fields)

    def grade(answer: str) -> float:
        text = answer.strip()
        fenced = FENCE.fullmatch(text)
        try:
            data = parse(fenced.group(1) if fenced else text)
        except ValueError:
            return 0.0
        if not checks:
            return 1.0
        if not isinstance(data, dict):
            return 0.0
        typed = sum(key in data and TYPES[kind](data[key]) for key, kind in shape.items())
        equal = sum(key in data and same(data[key], value) for key, value in fields.items())
        return (typed + equal) / checks

    return grade


class Scorer(NamedTuple):
    """The function that makes a scorer's grader, and the settings it reads."""

    grader: Callable[[Expected], Grade]
    settings: tuple[str, ...]


SCORERS = {
    "contains": Scorer(_contains, ("expected", "ignore_case")),
    "exact": Scorer(_exact, ("expected", "ignore_case")),
    "json": Scorer(_json, ("shape", "fields")),
    "regex": Scorer(_regex, ("patterns", "must_not", "ignore_case")),
}


def _grader(expected: object) -> Grade:
    if not isinstance(expected, dict):
        raise ValueError("it is not a JSON object")
    name = expected.get("scorer")
    if not isinstance(name, str) or name not in SCORERS:
        raise ValueError(f"scorer must be one of {', '.join(SCORERS)}")
    scorer = SCORERS[name]
    refuse_unknown(f"{name} setting", expected, ("scorer", "description", *scorer.settings))
    return scorer.grader(expected)


def validate(expected: object) -> None:
    """Raise ValueError when an expected.json cannot be scored.

    A suite is checked when it loads, so a broken case stops a run before any model call is spent.
    """
    _grader(expected)


def score(answer: str, expected: Expected) -> float:
    """Grade an answer with the scorer its expected.json names.

    The score is rounded to four places, so that a mean stored in the ledger reads the same
    everywhere.
    """
    return round(_grader(expected)(answer), 4)
