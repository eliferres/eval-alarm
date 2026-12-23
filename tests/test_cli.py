"""The command end to end: real processes, the fake model, exit codes."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

from helpers import FAKE_MODEL, ROOT, FolderCase, exact_cases, make_suite, write


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class CommandCase(FolderCase):
    def setUp(self) -> None:
        super().setUp()
        os.environ["PYTHONPATH"] = str(ROOT)  # FolderCase puts the environment back
        self.prompt = write(self.root / "prompts" / "p.md", "Label: {{case}}")
        command = f"{sys.executable} {FAKE_MODEL}"
        settings = {"prompt": "../prompts/p.md", "command": command, "runs": 1}
        self.suite = make_suite(self.root, settings=settings)
        self.results = Path(self.suite, "results.jsonl")

    def cli(self, *args: str, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "eval_alarm", *args],
            cwd=self.root,
            env={**os.environ, **environment},
            capture_output=True,
            text=True,
            check=False,
        )

    def score(self, *answers: str) -> subprocess.CompletedProcess[str]:
        """Run the suite with a model that gives these answers."""
        self.answer(*answers)
        return self.cli("run", self.suite)

    def assert_one_line(self, done: subprocess.CompletedProcess[str], words: str) -> None:
        """The command must have ended in exit 2 and exactly this line on stderr."""
        self.assertEqual((done.returncode, done.stderr), (2, f"eval-alarm: {words}\n"))
        self.assertEqual(done.stdout, "")


class TestUsage(CommandCase):
    def test_version(self) -> None:
        self.assertEqual(self.cli("--version").stdout, "eval-alarm 0.1.0\n")

    def test_help_names_every_command(self) -> None:
        done = self.cli("--help")
        self.assertEqual(done.returncode, 0)
        for command in ("run", "check", "verify"):
            self.assertRegex(done.stdout, rf"\n    {command} +\w+")

    def test_a_usage_error_is_one_line(self) -> None:
        for args, words in (
            ((), "the following arguments are required: {run,check,verify} (see --help)"),
            (("run",), "the following arguments are required: SUITE (see --help)"),
            (("check", "x", "--jsn"), "unrecognized arguments: --jsn (see --help)"),
            (
                ("run", "x", "--runs", "0"),
                "argument --runs: '0' is not a whole number of 1 or more (see --help)",
            ),
            (
                ("run", "x", "--runs", "two"),
                "argument --runs: 'two' is not a whole number of 1 or more (see --help)",
            ),
        ):
            with self.subTest(args):
                self.assert_one_line(self.cli(*args), words)

    def test_the_budget_comes_from_the_option_then_the_environment(self) -> None:
        dry = ("run", self.suite, "--dry")
        self.assertEqual(self.cli(*dry, EVAL_ALARM_BUDGET="1").returncode, 1)
        self.assertEqual(self.cli(*dry, "--budget", "2", EVAL_ALARM_BUDGET="1").returncode, 0)
        self.assertIn("6 planned", self.cli(*dry, "--runs", "3").stdout)
        words = "is not a whole number of 0 or more"
        self.assert_one_line(self.cli(*dry, EVAL_ALARM_BUDGET="lots"), f"budget 'lots' {words}")
        self.assert_one_line(self.cli(*dry, "--budget", "-1"), f"budget '-1' {words}")


class TestRun(CommandCase):
    def test_a_clean_run_exits_zero(self) -> None:
        done = self.score("positive", "negative")
        self.assertEqual(done.returncode, 0)
        self.assertIn("sentiment: mean 1.00, spread none over 2 scored runs", done.stdout)

    def test_a_failed_call_exits_one(self) -> None:
        self.assertEqual(self.score("positive", "!fail").returncode, 1)

    def test_a_suite_too_small_for_its_margins_warns_on_stderr(self) -> None:
        done = self.cli("check", self.suite)
        self.assertEqual(done.returncode, 0)
        words = "eval-alarm: warning: sentiment: drop_margin 0.05 is below one answer's weight"
        self.assertIn(words, done.stderr)

    def test_runs_from_the_command_line_feed_the_margin_warning(self) -> None:
        settings = {"command": "true"}
        big = make_suite(self.root, "big", settings=settings, cases=exact_cases(10))
        self.assertEqual(self.cli("run", big, "--dry").stderr, "")
        done = self.cli("run", big, "--dry", "--runs", "1")
        words = (
            "eval-alarm: warning: big: drop_margin 0.05 is below one answer's weight on the mean "
            "(1/10 = 0.10)"
        )
        self.assertIn(words, done.stderr)

    def test_over_budget_exits_one_with_one_line(self) -> None:
        done = self.cli("run", self.suite, "--budget", "1")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        words = (
            "eval-alarm: refused: the last 7 days used 0 of 1 model calls; "
            "this run needs 2, which would make 2"
        )
        self.assertEqual(done.stderr.splitlines()[-1], words)

    def test_a_models_message_cannot_change_the_terminal(self) -> None:
        done = self.score("!fail \x1b[31mrate limit\x1b[0m", "negative")
        self.assertIn(r"run 1 failed: exited 3: \x1b[31mrate limit\x1b[0m", done.stdout)
        self.assertNotIn("\x1b", done.stdout)

    def test_a_message_the_terminal_cannot_show_does_not_stop_the_run(self) -> None:
        self.answer("!fail can\u2019t reach the model", "negative")
        model = f"env PYTHONIOENCODING=utf-8 {sys.executable} {FAKE_MODEL}"
        done = self.cli("run", self.suite, "--cmd", model, PYTHONIOENCODING="latin-1")
        self.assertIn(r"exited 3: can\u2019t reach the model", done.stdout)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(self.results.exists(), "the run was not recorded")

    def test_an_answer_that_cannot_be_saved_is_a_warning(self) -> None:
        self.answer("y")
        name = "z" * 250  # with -r1.txt after it, longer than a file's name can be
        long = make_suite(self.root, "long", cases={name: ("x", exact_cases(1)["c0"][1])})
        done = self.cli("run", long, "--runs", "1", "--cmd", f"{sys.executable} {FAKE_MODEL}")
        self.assertEqual(done.returncode, 0)
        warning = done.stderr.splitlines()[-1]
        self.assertTrue(warning.startswith("eval-alarm: warning: "), warning)
        why = "z-r1.txt was not saved (File name too long); the run goes on"
        self.assertTrue(warning.endswith(why), warning)
        self.assertIn("long: mean 1.00, spread none over 1 scored runs", done.stdout)
        self.assertTrue(Path(long, "results.jsonl").exists(), "the run was not recorded")

    def test_a_record_that_cannot_be_written_is_shown_whole(self) -> None:
        write(self.results, "")
        lock = f"chmod 000 {self.results}"  # a model that takes the results away while it runs
        done = self.cli("run", self.suite, "--cmd", lock)
        self.assertEqual(done.returncode, 2)
        words, shown = done.stderr.splitlines()[-1].split(" Its record: ")
        self.assertEqual(
            words,
            f"eval-alarm: {self.results} cannot be written (Permission denied), "
            "so the run was not recorded.",
        )
        record = json.loads(shown)
        self.assertEqual((record["command"], record["mean"], record["scored"]), (lock, 0.0, 2))
        self.results.chmod(0o644)
        write(self.results, shown)
        self.assertIn("mean 0.00", self.cli("check", self.suite).stdout)


class TestStopping(CommandCase):
    def start(self, *, hangups_ignored: bool = False) -> tuple[subprocess.Popen[str], int]:
        """Start a run whose model hangs; return it and the model's process id.

        A new process inherits which signals are ignored, and Ctrl-C is ignored for everything that
        a script starts in the background, this suite included. So both are set here.
        """
        self.answer("!hang")
        hangup = signal.SIG_IGN if hangups_ignored else signal.SIG_DFL
        inherited = {signal.SIGHUP: hangup, signal.SIGINT: signal.SIG_DFL}
        kept = {signum: signal.signal(signum, action) for signum, action in inherited.items()}
        run = subprocess.Popen(
            [sys.executable, "-m", "eval_alarm", "run", self.suite],
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for signum, action in kept.items():
            signal.signal(signum, action)
        pid = Path(f"{self.answers}.pid")
        end = time.monotonic() + 10
        while not (pid.exists() and pid.read_text(encoding="utf-8")) and time.monotonic() < end:
            time.sleep(0.05)
        return run, int(pid.read_text(encoding="utf-8"))

    def assert_dies(self, pid: int) -> None:
        end = time.monotonic() + 5
        while alive(pid) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertFalse(alive(pid), "the model outlived the run")

    def test_a_signal_stops_the_model_and_has_its_own_exit_code(self) -> None:
        for signum, code, words in (
            (signal.SIGHUP, 129, "hung up"),
            (signal.SIGINT, 130, "interrupted"),
            (signal.SIGTERM, 143, "terminated"),
        ):
            Path(f"{self.answers}.pid").unlink(missing_ok=True)
            with self.subTest(signum.name):
                run, model = self.start()
                run.send_signal(signum)
                _, err = run.communicate(timeout=10)
                self.assertEqual(
                    (run.returncode, err.splitlines()[-1]), (code, f"eval-alarm: {words}")
                )
                self.assert_dies(model)
                self.assertFalse(self.results.exists(), "a stopped run was recorded")

    def test_a_closed_terminal_that_takes_the_output_with_it(self) -> None:
        run, model = self.start()
        for stream in (run.stdout, run.stderr):
            if stream:
                stream.close()
        run.send_signal(signal.SIGHUP)
        self.assertEqual(run.wait(timeout=10), 129)
        self.assert_dies(model)

    def test_a_run_started_with_nohup_outlives_the_terminal(self) -> None:
        run, _ = self.start(hangups_ignored=True)
        run.send_signal(signal.SIGHUP)
        run.send_signal(signal.SIGTERM)
        run.communicate(timeout=10)
        self.assertEqual(run.returncode, 143)


class TestCheck(CommandCase):
    def test_it_exits_one_on_an_alarm(self) -> None:
        for _ in range(3):
            self.score("positive", "negative")
        self.assertEqual(self.cli("check", self.suite).returncode, 0)
        self.score("positive", "it is negative")
        done = self.cli("check", self.suite)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stdout.startswith("ALARM sentiment DROP: mean 0.50"))

    def test_it_exits_one_when_a_call_failed(self) -> None:
        for _ in range(3):
            self.score("positive", "negative")
        self.assertEqual(self.score("positive", "!fail").returncode, 1)
        done = self.cli("check", self.suite)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(
            done.stdout, "INCOMPLETE sentiment: 1 call failed; mean 1.00 is not compared\n"
        )

    def test_the_verdicts_as_json(self) -> None:
        lines = ['{"mean": 1.0, "spread": 0.0, "failed": 0}'] * 4
        write(self.results, "\n".join([*lines, '{"mean": 0.2, "spread": 0.0}']))
        never = make_suite(self.root, "never")
        done = self.cli("check", self.suite, never, "--json")
        self.assertEqual(done.returncode, 1)
        alarmed = {
            "suite": "sentiment",
            "alarms": ["DROP", "SLIDE"],
            "finding": True,
            "mean": 0.2,
            "spread": 0.0,
            "baseline_runs": 4,
            "lowest": 1.0,
            "highest": 1.0,
            "average": 1.0,
            "widest_spread": 0.0,
            "status": "alarm",
            "skipped": 0,
        }
        idle = {
            "suite": "never",
            "alarms": [],
            "finding": False,
            "status": "no runs",
            "skipped": 0,
        }
        self.assertEqual(done.stdout, json.dumps([alarmed, idle], indent=2) + "\n")

    def test_lines_that_cannot_be_read_are_reported_not_fatal(self) -> None:
        self.score("positive", "negative")
        with self.results.open("ab") as file:
            file.write(b'\xff\n{"mean": NaN}\n{"mean": 0.')
        done = self.cli("check", self.suite)
        self.assertEqual(done.returncode, 0)
        self.assertIn("sentiment: 3 unreadable line(s) in results.jsonl skipped", done.stdout)
        verdict = json.loads(self.cli("check", self.suite, "--json").stdout)[0]
        self.assertEqual((verdict["skipped"], verdict["mean"]), (3, 1.0))

    def test_a_cut_off_last_line_does_not_swallow_the_next_run(self) -> None:
        for _ in range(3):
            self.score("positive", "negative")
        with self.results.open("a", encoding="utf-8") as file:
            file.write('{"mean": 0.')
        self.score("positive", "it is negative")
        done = self.cli("check", self.suite)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stdout.startswith("ALARM sentiment DROP: mean 0.50"), done.stdout)
        self.assertIn("1 unreadable line(s) in results.jsonl skipped", done.stdout)


class TestVerify(CommandCase):
    def test_it_refuses_an_edit_that_was_never_rescored(self) -> None:
        self.assertEqual(self.cli("verify", self.suite).returncode, 1)  # never scored
        self.score("positive", "negative")
        self.assertEqual(self.cli("verify", self.suite).returncode, 0)
        write(self.prompt, "Classify: {{case}}")
        done = self.cli("verify", self.suite, "--json")
        self.assertEqual(done.returncode, 1)
        verdict = {
            "suite": "sentiment",
            "changed": [str(self.prompt)],
            "added": [],
            "removed": [],
            "status": "stale",
            "skipped": 0,
            "finding": True,
        }
        self.assertEqual(done.stdout, json.dumps([verdict], indent=2) + "\n")
        self.score("positive", "negative")
        self.assertEqual(self.cli("verify", self.suite).returncode, 0)


class TestErrors(CommandCase):
    def test_a_broken_suite(self) -> None:
        config = write(Path(self.suite, "suite.json"), "{")
        words = (
            f"{config} is not valid JSON (Expecting property name enclosed in double quotes: "
            "line 1 column 2 (char 1))"
        )
        for command in ("run", "check", "verify"):
            with self.subTest(command):
                self.assert_one_line(self.cli(command, self.suite), words)

    def test_a_file_that_cannot_be_read(self) -> None:
        self.score("positive", "negative")
        self.results.chmod(0)
        done = self.cli("check", self.suite)
        self.assertEqual(done.returncode, 2)
        line = f"eval-alarm: {self.results}: Permission denied"
        self.assertEqual(done.stderr.splitlines()[-1], line)

    def test_a_name_from_outside_cannot_break_its_line(self) -> None:
        folder = self.root / "a\n\x1b[2Jb"
        self.assert_one_line(
            self.cli("check", str(folder)), rf"suite {self.root}/a\n\x1b[2Jb is not a folder"
        )

    def test_a_bug_ends_in_one_line_too(self) -> None:
        code = (
            "import sys; from eval_alarm import cli; cli.load = None; "
            "sys.exit(cli.main(['check', 'x']))"
        )
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        words = "internal error: TypeError: 'NoneType' object is not callable"
        self.assert_one_line(done, words)

    def test_an_output_closed_from_the_start_costs_no_run(self) -> None:
        self.answer("positive", "negative")
        command = [sys.executable, "-m", "eval_alarm", "run", self.suite]
        shell = ["sh", "-c", 'exec "$@" >&- 2>&-', "sh"]
        done = subprocess.run([*shell, *command], cwd=self.root, check=False)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(self.results.read_text(encoding="utf-8"))["mean"], 1.0)

    def test_an_output_nobody_reads_costs_no_run(self) -> None:
        self.answer("positive", "negative")
        run = subprocess.Popen(
            [sys.executable, "-m", "eval_alarm", "run", self.suite],
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if run.stdout and run.stderr:
            run.stdout.close()
            last = run.stderr.read().splitlines()[-1]
            run.stderr.close()
            self.assertEqual(last, "eval-alarm: cannot write the output: Broken pipe")
        self.assertEqual(run.wait(), 2)
        self.assertEqual(json.loads(self.results.read_text(encoding="utf-8"))["mean"], 1.0)


if __name__ == "__main__":
    unittest.main()
