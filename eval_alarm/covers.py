"""The files a suite covers, and the fingerprint that shows when one of them has changed."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from typing import NoReturn, TypedDict

from . import ledger
from .settings import SuiteError

SKIPPED_FOLDERS = {"__pycache__", "node_modules"}


class Covered(TypedDict):
    """The part of a suite that says what it covers: paths, read from the suite's folder."""

    dir: str
    covers: list[str]


def _raise(error: OSError) -> NoReturn:
    raise error


def _walk(top: str) -> Iterator[str]:
    """Yield the path of every file under a folder, in name order.

    Linked folders are followed, since a skill often links shared files in and an edit there changes
    what the model sees. A folder that cannot be opened stops the walk: an edit inside it would
    otherwise pass unseen.
    """
    seen = set()
    for folder, folders, files in os.walk(top, onerror=_raise, followlinks=True):
        real = os.path.realpath(folder)
        if real in seen:  # a link back to a folder that is already walked
            folders.clear()
            continue
        seen.add(real)
        if "cases" in folders and "results.jsonl" in files:
            files.remove("results.jsonl")  # a suite's history, which its next run changes
        # Hidden names are what editors, tools and the system leave behind (.DS_Store, swap files).
        # A fresh checkout lacks them, so they must not count.
        folders[:] = sorted(
            name for name in folders if name[0] != "." and name not in SKIPPED_FOLDERS
        )
        yield from (os.path.join(folder, name) for name in sorted(files) if name[0] != ".")


def _files(suite: Covered, entry: str) -> Iterator[tuple[str, str]]:
    """Yield every file under a covers entry: its path as the entry spells it, and as opened."""
    target = os.path.join(suite["dir"], entry)
    if os.path.isfile(target):
        yield entry, target
    elif os.path.isdir(target):
        for path in _walk(target):
            yield f"{entry.rstrip('/')}/{os.path.relpath(path, target)}", path


def _sha256(path: str) -> str:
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
        if os.path.exists(path) and not os.path.isfile(path):
            return False  # a pipe or a socket holds no text, and opening one can wait forever
        real = os.path.realpath(path)
        return real != results and not real.startswith(state)

    prints: dict[str, str] = {}
    for entry in suite["covers"]:
        files = [(recorded, path) for recorded, path in _files(suite, entry) if counts(path)]
        if strict and not files:
            there = os.path.exists(os.path.join(suite["dir"], entry))
            why = "which holds no file to compare" if there else "which does not exist"
            raise SuiteError(f"suite {suite['dir']}: covers names {entry}, {why}")
        prints.update((recorded, _sha256(path)) for recorded, path in files)
    return prints
