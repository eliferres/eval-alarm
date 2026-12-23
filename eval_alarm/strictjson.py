"""JSON as the standard has it, where Python is looser: NaN is no value, and true is no number."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, NoReturn

if TYPE_CHECKING:
    from typing import TypeGuard


def _refuse(constant: str) -> NoReturn:
    raise ValueError(f"{constant} is not a JSON value")


# One decoder for every call: json.loads would build a new one for each line of a ledger.
_DECODER = json.JSONDecoder(parse_constant=_refuse)


def parse(text: str) -> Any:
    """Read one JSON value; ValueError says why the text does not hold one."""
    if text.startswith("\ufeff"):
        raise ValueError("it starts with a byte order mark")
    try:
        return _DECODER.decode(text)
    except RecursionError:
        raise ValueError("it is nested too deeply") from None


def is_integer(value: object) -> TypeGuard[int]:
    """Tell a whole number from everything else, true and false included."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value: object) -> TypeGuard[float]:
    """Tell a number from everything else, true and false included."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_share(value: object) -> TypeGuard[float]:
    """Tell whether a value is a number from 0 to 1, as every score and margin is."""
    return is_number(value) and 0 <= value <= 1


def same(got: object, want: object) -> bool:
    """Compare two JSON values: true never equals 1, though 1 and 1.0 are the same number."""
    if isinstance(got, bool) or isinstance(want, bool):
        return got is want
    if isinstance(got, dict) and isinstance(want, dict):
        return got.keys() == want.keys() and all(same(got[key], want[key]) for key in want)
    if isinstance(got, list) and isinstance(want, list):
        return len(got) == len(want) and all(map(same, got, want))
    return got == want
