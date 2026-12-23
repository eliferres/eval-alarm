"""Builds suite folders on disk, and gives a test its own folder or its own copy of the checkout."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FAKE_MODEL = ROOT / "tests" / "fake_model.py"
NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)

Expected = Mapping[str, object]
TWO_CASES: Mapping[str, tuple[str, Expected]] = {
    "praise": ("I love it", {"scorer": "exact", "expected": "positive"}),
    "refund": ("It broke, refund me", {"scorer": "exact", "expected": "negative"}),
}


def write(path: Path | str, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def make_suite(
    root: Path,
    name: str = "sentiment",
    settings: Mapping[str, object] | None = None,
    cases: Mapping[str, tuple[str, Expected]] = TWO_CASES,
) -> str:
    """A suite folder under root; cases maps a name to the prompt text and the expected.json."""
    folder = root / name
    if settings is not None:
        write(folder / "suite.json", json.dumps(settings))
    for case, (prompt, expected) in cases.items():
        write(folder / "cases" / case / "prompt.md", prompt)
        write(folder / "cases" / case / "expected.json", json.dumps(expected))
    return str(folder)


def exact_cases(count: int) -> dict[str, tuple[str, Expected]]:
    return {f"c{n}": ("x", {"scorer": "exact", "expected": "y"}) for n in range(count)}


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@contextmanager
def checkout() -> Iterator[tuple[Path, dict[str, str]]]:
    """A copy of the checkout, and an environment to run commands in it.

    `eval-alarm` on PATH stands in for the installed command and runs the copy's package. The state
    folder is empty, so a run starts from the same budget every time.
    """
    unwanted = shutil.ignore_patterns(".*", "__pycache__", "build", "dist", "*.egg-info")
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder, "eval-alarm")
        shutil.copytree(ROOT, copy, ignore=unwanted)
        command = write(
            Path(folder, "bin", "eval-alarm"),
            f'#!/bin/sh\nexec "{sys.executable}" -m eval_alarm "$@"\n',
        )
        command.chmod(0o755)
        environment = {
            **os.environ,
            "EVAL_ALARM_STATE_DIR": str(Path(folder, "state")),
            "PYTHONPATH": str(copy),
            "PATH": f"{command.parent}{os.pathsep}{os.environ.get('PATH', '')}",
        }
        environment.pop("EVAL_ALARM_BUDGET", None)
        yield copy, environment


class FolderCase(unittest.TestCase):
    """A test with a folder of its own, and the state folder inside it."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / "state"
        self.answers = self.root / "answers.json"
        settings = {"EVAL_ALARM_STATE_DIR": str(self.state), "FAKE_ANSWERS": str(self.answers)}
        environment = mock.patch.dict(os.environ, settings)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("EVAL_ALARM_BUDGET", None)

    def answer(self, *answers: str) -> None:
        """Set what the fake model says from here on, one answer per call."""
        write(self.answers, json.dumps(answers))
        Path(f"{self.answers}.n").unlink(missing_ok=True)

    def pid(self, name: str = "pid") -> int:
        """The process id that the fake model wrote down, waited for if need be."""
        path, end = Path(f"{self.answers}.{name}"), time.monotonic() + 10
        while not (path.exists() and path.read_text(encoding="utf-8")) and time.monotonic() < end:
            time.sleep(0.05)
        return int(path.read_text(encoding="utf-8"))

    def assert_dies(self, pid: int) -> None:
        end = time.monotonic() + 5
        while alive(pid) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertFalse(alive(pid), "the process outlived the run")

    def asked(self) -> list[dict[str, object]]:
        """Every call the fake model received."""
        lines = Path(f"{self.answers}.prompts").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]
