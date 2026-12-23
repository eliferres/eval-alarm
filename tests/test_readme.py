"""What the README shows has to work as written."""

from __future__ import annotations

import json
import re
import subprocess
import unittest

from helpers import ROOT, checkout

from eval_alarm.scorers import SCORERS, TYPES
from eval_alarm.settings import DEFAULTS, checked

README = (ROOT / "README.md").read_text(encoding="utf-8")


def first_block(language: str) -> str:
    found = re.search(rf"```{language}\n(.*?)```", README, re.DOTALL)
    assert found, f"the README has no {language} block"
    return found.group(1)


class TestReadme(unittest.TestCase):
    def test_the_install_block_runs_as_written(self) -> None:
        """Its eval-alarm lines run in a copy of the checkout, which stands in for the clone."""
        lines = [
            line for line in first_block("bash").splitlines() if line.startswith("eval-alarm ")
        ]
        self.assertTrue(lines, "the first block runs no eval-alarm command")
        with checkout() as (copy, environment):
            for line in lines:
                done = subprocess.run(
                    ["bash", "-c", line],
                    cwd=copy,
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(done.returncode, 0, f"{line}\n{done.stdout}{done.stderr}")

    def test_the_suite_json_example_names_every_setting_and_its_default(self) -> None:
        shown = json.loads(first_block("json"))
        self.assertEqual(shown.keys(), DEFAULTS.keys())
        settings = checked(shown)
        for key in ("runs", "timeout", "alarm"):
            with self.subTest(key):
                self.assertEqual(settings[key], DEFAULTS[key])

    def test_every_scorer_and_type_is_listed(self) -> None:
        rows = re.findall(r"^\| `(\w+)` \| .* \| .* \|$", README, re.MULTILINE)
        self.assertEqual(sorted(set(rows) & set(SCORERS)), sorted(SCORERS))
        for kind in TYPES:
            with self.subTest(kind):
                self.assertIn(f"`{kind}`", README)


if __name__ == "__main__":
    unittest.main()
