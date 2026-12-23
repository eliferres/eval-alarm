from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

from helpers import FAKE_MODEL, FolderCase

from eval_alarm.model import call_model


class TestCallModel(FolderCase):
    def ask(self, answer: str, timeout: int = 30) -> tuple[str, str | None]:
        self.answer(answer)
        return call_model([sys.executable, str(FAKE_MODEL)], "Label: é", timeout)

    def test_the_prompt_goes_in_and_the_answer_comes_out(self) -> None:
        self.assertEqual(self.ask("¡sí, perfecto!"), ("¡sí, perfecto!\n", None))
        self.assertEqual(self.asked(), [{"argv": [], "prompt": "Label: é"}])

    def test_a_model_that_fails_gives_the_last_line_of_its_complaint(self) -> None:
        for answer, error in (
            ("!fail", "exited 3: model unavailable"),
            ("!fail Traceback:\n  rate limited \n\n", "exited 3:   rate limited"),
            ("!fail " + "x" * 300, "exited 3: " + "x" * 200),
            ("!fail \n", "exited 3"),
        ):
            with self.subTest(answer[:20]):
                self.assertEqual(self.ask(answer), ("", error))

    def test_a_command_that_cannot_start(self) -> None:
        for argv, error in (
            (["no-such-model"], "could not start no-such-model (No such file or directory)"),
            ([str(self.root)], f"could not start {self.root} (Permission denied)"),
            (["echo", "a\0b"], "could not start echo (embedded null byte)"),
        ):
            with self.subTest(argv):
                self.assertEqual(call_model(argv, "x", 30), ("", error))

    def test_a_model_that_hangs_is_killed(self) -> None:
        self.assertEqual(self.ask("!hang", timeout=1), ("", "timed out after 1s"))
        self.assertTrue(Path(f"{self.answers}.pid").exists())

    def test_a_process_that_left_the_group_does_not_hold_the_run_up(self) -> None:
        started = time.monotonic()
        self.assertEqual(self.ask("!stray", timeout=1), ("partial\n", "timed out after 1s"))
        self.assertLess(time.monotonic() - started, 6, "the stray process was waited for")

    def test_an_answer_that_is_not_utf8_is_kept_as_far_as_it_can_be(self) -> None:
        self.assertEqual(self.ask("!latin caf\u00e9"), ("caf\ufffd", None))


if __name__ == "__main__":
    unittest.main()
