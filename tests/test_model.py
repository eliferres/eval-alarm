from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest import mock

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

    def test_a_model_can_be_called_from_another_thread(self) -> None:
        with ThreadPoolExecutor() as pool:
            answer = pool.submit(call_model, ["cat"], "hello", 30).result()
        self.assertEqual(answer, ("hello", None))

    def test_a_command_that_cannot_start_leaves_the_signals_as_they_were(self) -> None:
        before = signal.signal(signal.SIGTERM, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGTERM, before)
        call_model(["no-such-model"], "x", 30)
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.default_int_handler)

    def test_a_model_that_hangs_is_killed(self) -> None:
        self.assertEqual(self.ask("!hang", timeout=1), ("", "timed out after 1s"))
        self.assertTrue(Path(f"{self.answers}.pid").exists())

    def test_a_model_that_hangs_takes_its_own_children_with_it(self) -> None:
        self.assertEqual(self.ask("!parent", timeout=1), ("", "timed out after 1s"))
        self.assert_dies(self.pid("child"))

    def test_a_stop_while_the_model_starts_is_held_until_it_can_be_killed(self) -> None:
        started, start = [], subprocess.Popen

        def start_and_stop(argv: list[str], **options: Any) -> subprocess.Popen[bytes]:
            """Start the model, and send the signal before the caller has heard of it."""
            model: subprocess.Popen[bytes] = start(argv, **options)
            started.append(model.pid)
            os.kill(os.getpid(), signum)
            return model

        for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            before = signal.signal(signum, signal.default_int_handler)
            with self.subTest(signum.name), mock.patch.object(subprocess, "Popen", start_and_stop):
                with self.assertRaises(KeyboardInterrupt):
                    call_model(["sleep", "30"], "x", 5)
                self.assertIs(signal.getsignal(signum), signal.default_int_handler)
                self.assert_dies(started[-1])
            signal.signal(signum, before)

    def test_a_signal_that_is_ignored_stays_ignored_for_the_model(self) -> None:
        before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGHUP, before)
        code = "import signal; print(signal.getsignal(signal.SIGHUP) is signal.SIG_IGN)"
        self.assertEqual(call_model([sys.executable, "-c", code], "", 30), ("True\n", None))

    def test_a_process_that_left_the_group_does_not_hold_the_run_up(self) -> None:
        started = time.monotonic()
        self.assertEqual(self.ask("!stray", timeout=1), ("partial\n", "timed out after 1s"))
        self.assertLess(time.monotonic() - started, 6, "the stray process was waited for")

    def test_an_answer_that_is_not_utf8_is_kept_as_far_as_it_can_be(self) -> None:
        self.assertEqual(self.ask("!latin caf\u00e9"), ("caf\ufffd", None))


if __name__ == "__main__":
    unittest.main()
