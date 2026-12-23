"""demo/transcript.json is the recorded session that the README picture is drawn from.

These tests replay it, and fail when what the tool really prints drifts away from it. Every command
runs with bash, in order, in a fresh copy of the checkout. The committed history in
demo/sentiment/results.jsonl is what the first check is judged against, and the copy's runs never
reach the checkout.

UPDATE_DEMO_TRANSCRIPT=1 rewrites the transcript from the replay instead of comparing; that is the
only way the file is meant to change.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from typing import NamedTuple, TypedDict

from helpers import ROOT, checkout

TRANSCRIPT = ROOT / "demo" / "transcript.json"
PICTURE = ROOT / "demo" / "terminal.svg"
SVG = "{http://www.w3.org/2000/svg}"


class Entry(TypedDict):
    """One command of the session."""

    cmd: str
    out: str
    status: int


class Row(NamedTuple):
    """One drawn row: a command ("cmd"), the rest of a wrapped one ("cont") or output ("out")."""

    kind: str
    text: str


def recorded() -> list[Entry]:
    entries: list[Entry] = json.loads(TRANSCRIPT.read_text(encoding="utf-8"))
    return entries


def replay() -> list[Entry]:
    played: list[Entry] = []
    with checkout() as (copy, environment):
        for entry in recorded():
            done = subprocess.run(
                ["bash", "-c", entry["cmd"]],
                cwd=copy,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
            )
            out = done.stdout
            # macOS reports the temporary copy under /private/var as well as /var.
            for form in (os.path.realpath(copy), str(copy)):
                out = out.replace(form, "/path/to/checkout")
            played.append({"cmd": entry["cmd"], "out": out.rstrip("\n"), "status": done.returncode})
    return played


def picture_rows() -> list[Row]:
    rows = []
    for text in ET.parse(PICTURE).getroot().iter(f"{SVG}text"):
        spans = text.findall(f"{SVG}tspan")
        if text.get("font-size"):
            continue  # the window title
        if spans:
            rows.append(Row("cmd", spans[-1].text or ""))
        elif text.get("class") == "cmd":
            rows.append(Row("cont", (text.text or "")[4:]))
        else:
            rows.append(Row("out", text.text or ""))
    return rows


class TestDemoTranscript(unittest.TestCase):
    replayed: list[Entry]

    @classmethod
    def setUpClass(cls) -> None:
        cls.replayed = replay()
        if os.environ.get("UPDATE_DEMO_TRANSCRIPT"):
            text = json.dumps(cls.replayed, indent=2, ensure_ascii=False)
            TRANSCRIPT.write_text(f"{text}\n", encoding="utf-8")

    def test_each_command_prints_what_was_recorded(self) -> None:
        self.assertEqual(len(self.replayed), len(recorded()))
        for want, got in zip(recorded(), self.replayed):
            with self.subTest(want["cmd"]):
                self.assertEqual(got["out"], want["out"])
                self.assertEqual(got["status"], want["status"])

    def test_the_committed_history_vouches_for_the_demo_files(self) -> None:
        """A fresh clone's first verify passes, so the history has to fit the demo as it is."""
        done = subprocess.run(
            [sys.executable, "-m", "eval_alarm", "verify", "demo/sentiment"],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        words = "sentiment: current (10 covered files unchanged)\n"
        self.assertEqual((done.returncode, done.stdout), (0, words))

    def test_the_picture_draws_the_transcript_in_order(self) -> None:
        """Every drawn row traces back to the transcript, and nothing drawn is left over.

        A command's rows join up to the command. Each output row is the next line of output, or that
        line cut once at its end with an ellipsis. The picture may stop, but only between commands.
        """
        rows = picture_rows()
        self.assertTrue(rows, "the picture has no rows")
        for entry in recorded():
            if rows:
                self.assert_draws(entry, rows)
        self.assertEqual(rows, [], "the picture has rows the transcript does not account for")

    def assert_draws(self, entry: Entry, rows: list[Row]) -> None:
        """Take one command and its output off the front of the rows."""
        first = rows.pop(0)
        self.assertEqual(first.kind, "cmd", f"{first.text!r} should start {entry['cmd']!r}")
        parts = [first.text]
        while rows and rows[0].kind == "cont":
            parts.append(rows.pop(0).text)
        self.assertEqual(" ".join(part.removesuffix(" \\") for part in parts), entry["cmd"])
        for line in filter(str.strip, entry["out"].splitlines()):
            self.assertTrue(rows, f"the picture stops inside {entry['cmd']!r}")
            kind, shown = rows.pop(0)
            self.assertEqual(kind, "out", f"{shown!r} should be {line!r}")
            cut = shown.endswith("…") and line.startswith(shown[:-1]) and len(shown) <= len(line)
            self.assertTrue(shown == line or cut, f"{shown!r} should be {line!r}")


if __name__ == "__main__":
    unittest.main()
