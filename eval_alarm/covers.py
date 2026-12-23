"""The files a suite covers, and the fingerprint that shows when one of them has changed."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from typing import NamedTuple, TypedDict

from . import ledger
from .settings import SuiteError

SKIPPED_FOLDERS = {"__pycache__", "node_modules"}


class Covered(TypedDict):
    """The part of a suite that says what it covers: paths, read from the suite's folder."""

    dir: str
    covers: list[str]


class Found(NamedTuple):
    """What a covers entry leads to, by a name that starts with the entry as it is spelled.

    It is a file, or a folder that was reached before, by the name that it was listed under then.
    """

    name: str
    path: str
    listed_as: str | None = None


def _names(folder: str) -> tuple[set[str], set[str]]:
    """Name the files and the folders in a folder that count.

    Hidden names are what editors, tools and the system leave behind (.DS_Store, swap files). A
    fresh checkout lacks them, so they must not count. Nor does the history of a suite, which its
    next run changes.
    """
    names = {name for name in os.listdir(folder) if name[0] != "."}
    folders = {name for name in names if os.path.isdir(os.path.join(folder, name))}
    files = names - folders
    if "cases" in folders:
        files.discard("results.jsonl")
    return files, folders - SKIPPED_FOLDERS


def _walk(name: str, folder: str, walked: dict[str, str], linked: bool = False) -> Iterator[Found]:
    """Yield what a folder holds, each folder's own files first, in name order.

    Linked folders are followed, since a skill often links shared files in and an edit there changes
    what the model sees. No folder is walked twice, so folders that link to each other come to an
    end. When a link leads to one again, the folder itself is yielded: that way to it can appear, go
    or lead elsewhere. A link back up to a folder that it is in shows nothing new, and is left out.
    A folder that cannot be opened raises OSError: an edit inside it would otherwise pass unseen.
    """
    real = os.path.realpath(folder)
    if real in walked:
        place = os.path.realpath(os.path.dirname(folder))
        if linked and not f"{place}{os.sep}".startswith(f"{real}{os.sep}"):
            yield Found(name, folder, walked[real])
        return
    walked[real] = name
    files, folders = _names(folder)
    for each in sorted(files):
        yield Found(f"{name}/{each}", os.path.join(folder, each))
    for each in sorted(folders):
        path = os.path.join(folder, each)
        yield from _walk(f"{name}/{each}", path, walked, linked or os.path.islink(path))


def _found(suite: Covered, entry: str) -> Iterator[Found]:
    """Yield everything that a covers entry leads to."""
    target = os.path.join(suite["dir"], entry)
    if os.path.isfile(target):
        yield Found(entry, target)
    elif os.path.isdir(target):
        yield from _walk(entry.rstrip("/"), target, {})


def _sha256(found: Found) -> str:
    """Hash the bytes of a file, or the name that a folder was listed under before.

    That name reads the same in every checkout, which the path that a link holds may not.
    """
    if found.listed_as is not None:
        return hashlib.sha256(os.fsencode(found.listed_as)).hexdigest()
    path = found.path
    if not os.path.exists(path):
        raise SuiteError(f"{path} is a link to {os.readlink(path)}, which does not exist")
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(suite: Covered, strict: bool = True) -> dict[str, str]:
    """Map every covered file, by its path as suite.json spells it, to the sha256 of its bytes.

    strict refuses a covers entry that names nothing. That is right before a run, where a typo would
    fingerprint nothing, and wrong for verify, where a deleted file is a change to report.
    """
    # What this tool writes changes with every run, so a suite inside a folder that it covers would
    # never verify: its results and the state folder stay out of the fingerprint.
    results = os.path.realpath(ledger.results_path(suite["dir"]))
    state = os.path.realpath(ledger.state_dir()) + os.sep

    def counts(path: str) -> bool:
        if os.path.exists(path) and not (os.path.isfile(path) or os.path.isdir(path)):
            return False  # a pipe or a socket holds no text, and opening one can wait forever
        real = os.path.realpath(path)
        return real != results and not f"{real}{os.sep}".startswith(state)

    prints: dict[str, str] = {}
    for entry in suite["covers"]:
        found = [each for each in _found(suite, entry) if counts(each.path)]
        if strict and not found:
            there = os.path.exists(os.path.join(suite["dir"], entry))
            why = "which holds no file to compare" if there else "which does not exist"
            raise SuiteError(f"suite {suite['dir']}: covers names {entry}, {why}")
        prints.update((each.name, _sha256(each)) for each in found)
    return prints
