from __future__ import annotations

import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from helpers import FAKE_MODEL, NOW, FolderCase, make_suite, write

from eval_alarm import ledger, runner
from eval_alarm.alarm import usable, verify
from eval_alarm.suite import Suite, SuiteError, load


class RunnerCase(FolderCase):
    def setUp(self) -> None:
        super().setUp()
        self.said: list[str] = []
        self.command = f"{sys.executable} {FAKE_MODEL} --model {{model}}"

    def run_suites(
        self,
        *folders: str,
        budget: int = 100,
        dry: bool = False,
        runs: int = 2,
        now: datetime = NOW,
    ) -> list[runner.RunRecord]:
        suites = [load(folder) for folder in folders]
        overrides: runner.Overrides = {"command": self.command, "model": "small", "runs": runs}
        return runner.run_all(suites, overrides, budget, now, dry, self.said.append)

    def reserved(self) -> list[dict[str, object]]:
        budget = self.state / "budget.jsonl"
        lines = budget.read_text(encoding="utf-8").splitlines() if budget.exists() else []
        return [json.loads(line) for line in lines]

    def kept(self) -> list[Path]:
        """Every answer kept on disk."""
        return sorted((self.state / "answers").glob("*/*/*.txt"))


class TestRun(RunnerCase):
    def test_a_run_scores_every_case_and_appends_one_record(self) -> None:
        self.answer("positive", "positive", "negative", "neutral")
        folder = make_suite(self.root)
        (record,) = self.run_suites(folder)
        self.assertEqual([read["score"] for read in record["runs"]], [1.0, 1.0, 1.0, 0.0])
        self.assertEqual(record["case_means"], {"praise": 1.0, "refund": 0.5})
        self.assertEqual((record["mean"], record["spread"]), (0.75, 0.5))
        self.assertEqual((record["model"], record["command"]), ("small", self.command))
        self.assertEqual(record["started"], "2026-10-02T12:00:00+00:00")
        written = Path(folder, "results.jsonl").read_text(encoding="utf-8")
        self.assertEqual(written, json.dumps(record) + "\n")
        self.assertEqual(
            self.said,
            [
                "  praise  1.00  1.00",
                "  refund  1.00  0.00",
                "sentiment: mean 0.75, spread 0.50 over 4 scored runs",
                "budget: 4 of 100 model calls used in the last 7 days",
            ],
        )

    def test_the_model_placeholder_reaches_the_command(self) -> None:
        self.answer("positive", "negative")
        self.run_suites(make_suite(self.root), runs=1)
        self.assertEqual(self.asked()[0], {"argv": ["--model", "small"], "prompt": "I love it"})

    def test_a_failed_call_is_recorded_and_kept_out_of_the_mean(self) -> None:
        self.answer("positive", "!fail", "negative", "negative")
        (record,) = self.run_suites(make_suite(self.root))
        self.assertEqual(
            record["runs"][1],
            {"case": "praise", "run": 2, "score": None, "error": "exited 3: model unavailable"},
        )
        self.assertEqual((record["mean"], record["scored"], record["failed"]), (1.0, 3, 1))
        self.assertEqual(record["spread"], 0.0)  # praise was read once, refund twice alike
        self.assertEqual(
            self.said[:4],
            [
                "  praise  1.00  fail",
                "          run 2 failed: exited 3: model unavailable",
                "  refund  1.00  1.00",
                "sentiment: mean 1.00, spread 0.00 over 3 scored runs, 1 failed",
            ],
        )

    def test_a_hung_model_is_timed_out(self) -> None:
        self.answer("!hang")
        cases = {"only": ("x", {"scorer": "exact", "expected": "y"})}
        folder = make_suite(self.root, settings={"timeout": 1}, cases=cases)
        (record,) = self.run_suites(folder, runs=1)
        self.assertEqual(record["runs"][0]["error"], "timed out after 1s")
        self.assertIsNone(record["mean"])

    def test_a_command_that_does_not_exist_fails_each_call(self) -> None:
        self.command = "no-such-model-command-here"
        (record,) = self.run_suites(make_suite(self.root), runs=1)
        for read in record["runs"]:
            words = "could not start no-such-model-command-here (No such file or directory)"
            self.assertEqual(read["error"], words)

    def test_every_answer_is_kept_on_disk(self) -> None:
        self.answer("positive", "!fail")
        self.run_suites(make_suite(self.root), runs=1)
        kept = {path.name: path.read_text(encoding="utf-8") for path in self.kept()}
        self.assertEqual(kept, {"praise-r1.txt": "positive\n", "refund-r1.txt": ""})
        self.assertEqual({path.parent.name for path in self.kept()}, {"20261002T120000000000Z"})

    def test_two_suites_with_one_name_keep_separate_answers(self) -> None:
        self.answer("positive", "negative", "positive", "negative")
        self.run_suites(make_suite(self.root / "a"), make_suite(self.root / "b"), runs=1)
        folders = {path.parent.parent.name for path in self.kept()}
        self.assertEqual(len(folders), 2, folders)
        self.assertTrue(all(name.startswith("sentiment-") for name in folders))

    def test_a_suite_named_twice_keeps_the_answers_of_both_runs(self) -> None:
        said = ["positive", "negative", "one", "two", "three", "four"]
        self.answer(*said)
        folder = make_suite(self.root)
        self.run_suites(folder, folder, folder, runs=1)
        kept = sorted(path.read_text(encoding="utf-8").strip() for path in self.kept())
        self.assertEqual(kept, sorted(said))

    def test_the_record_carries_the_covered_files(self) -> None:
        write(self.root / "prompts" / "p.md", "Label: {{case}}")
        self.answer("positive", "negative")
        folder = make_suite(self.root, settings={"prompt": "../prompts/p.md"})
        (record,) = self.run_suites(folder, runs=1)
        cases = [
            f"cases/{case}/{file}"
            for case in ("praise", "refund")
            for file in ("expected.json", "prompt.md")
        ]
        self.assertEqual(list(record["covers"]), ["../prompts/p.md", *cases, "suite.json"])

    def test_a_history_kept_elsewhere_is_made_by_the_first_run(self) -> None:
        self.answer("positive", "negative")
        folder, history = make_suite(self.root), self.root / "history"
        history.mkdir()
        Path(folder, "results.jsonl").symlink_to(history / "sentiment.jsonl")
        self.run_suites(folder, runs=1)
        self.assertEqual(ledger.read_results(str(history / "sentiment.jsonl"))[0][0]["mean"], 1.0)

    def test_a_folder_whose_name_is_not_utf8_has_a_place_for_its_answers(self) -> None:
        # Not every system can make such a folder, so only its name is used.
        where = os.fsdecode(b"/evals of caf\xe9/sentiment")
        suite: Suite = {**load(make_suite(self.root)), "dir": where}
        made = runner._answers_folder(suite, NOW)
        self.assertRegex(made.parent.name, r"^sentiment-[0-9a-f]{8}$")


class TestAnEditDuringTheStart(RunnerCase):
    """An edit saved while a run starts was sent to the model, or shows as a change."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = make_suite(self.root)
        self.prompt = Path(self.folder, "cases", "praise", "prompt.md")
        self.answer("positive", "negative")

    def edit(self) -> None:
        write(self.prompt, "I like it")

    def status(self) -> str:
        """What verify says after the run."""
        rows = ledger.read_results(ledger.results_path(self.folder)).rows
        return verify(load(self.folder), usable(rows))["status"]

    def test_between_the_first_reading_and_the_fingerprint(self) -> None:
        suite = load(self.folder)
        self.edit()
        with mock.patch(f"{__name__}.load", return_value=suite):
            self.run_suites(self.folder, runs=1)
        self.assertEqual((self.asked()[0]["prompt"], self.status()), ("I like it", "current"))

    def test_between_the_fingerprint_and_the_last_reading(self) -> None:
        def edited(folder: str) -> Suite:
            self.edit()
            return load(folder)

        with mock.patch.object(runner, "load", edited):
            self.run_suites(self.folder, runs=1)
        self.assertEqual((self.asked()[0]["prompt"], self.status()), ("I like it", "stale"))


class TestBudget(RunnerCase):
    def test_the_whole_plan_is_checked_before_anything_starts(self) -> None:
        folders = make_suite(self.root, "a"), make_suite(self.root, "b")
        with self.assertRaises(ledger.OverBudget) as caught:
            self.run_suites(*folders, budget=7)
        self.assertEqual(
            str(caught.exception),
            "the last 7 days used 0 of 7 model calls; this run needs 8, which would make 8",
        )
        self.assertFalse(self.kept(), "a model call was made")
        self.assertEqual(self.reserved(), [])

    def test_a_plan_that_fits_the_cap_but_not_what_is_left_of_it(self) -> None:
        self.answer(*["positive"] * 4)
        folder = make_suite(self.root)
        self.run_suites(folder, budget=7)
        with self.assertRaisesRegex(ledger.OverBudget, "used 4 of 7 .* would make 8"):
            self.run_suites(folder, budget=7)
        self.assertEqual(len(self.reserved()), 4)

    def test_each_planned_call_is_one_ledger_row(self) -> None:
        self.answer(*["positive"] * 4)
        self.run_suites(make_suite(self.root))
        rows = [(row["suite"], row["case"], row["run"]) for row in self.reserved()]
        self.assertEqual(
            rows,
            [("sentiment", case, run) for case in ("praise", "refund") for run in (1, 2)],
        )
        self.assertEqual(self.reserved()[0]["ts"], "2026-10-02T12:00:00+00:00")

    def test_the_week_is_rolling(self) -> None:
        self.answer(*["positive"] * 8)
        folder = make_suite(self.root)
        self.run_suites(folder, budget=4, now=NOW - timedelta(days=7, seconds=1))
        self.run_suites(folder, budget=4)  # the first run is now outside the window
        with self.assertRaises(ledger.OverBudget):
            self.run_suites(folder, budget=4, now=NOW + timedelta(days=6))

    def test_a_dry_run_prints_the_arithmetic_and_spends_nothing(self) -> None:
        self.assertEqual(self.run_suites(make_suite(self.root), dry=True, runs=3), [])
        self.assertEqual(
            self.said,
            [
                "sentiment: 2 cases x 3 runs = 6 model calls on small",
                "budget: 0 used in the last 7 days + 6 planned = 6 of 100",
                "fits; nothing was started (dry run)",
            ],
        )
        self.assertEqual(self.reserved(), [])

    def test_a_plan_too_big_to_write_out_is_refused_at_once(self) -> None:
        folder = make_suite(self.root)
        for dry in (True, False):
            with self.subTest(dry=dry), self.assertRaises(ledger.OverBudget):
                self.run_suites(folder, runs=10**12, dry=dry)

    def assert_costs_nothing(self, folder: Path) -> None:
        """A run must be refused for its results before anything is spent."""
        with self.assertRaises(SuiteError) as caught:
            self.run_suites(str(folder))
        words = "results.jsonl cannot be written, so the run could not be recorded"
        self.assertEqual(str(caught.exception), f"{folder}/{words}")
        self.assertEqual(self.reserved(), [])

    def test_nothing_is_spent_on_a_run_that_could_not_be_recorded(self) -> None:
        folder = Path(make_suite(self.root))
        results = write(folder / "results.jsonl", "")
        for mode in (0o444, 0o222):  # a record is added by a file that is open for both
            results.chmod(mode)
            with self.subTest(f"{mode:o}"):
                self.assert_costs_nothing(folder)
        results.unlink()
        folder.chmod(0o555)
        self.assert_costs_nothing(folder)
        folder.chmod(0o755)

    def test_nothing_is_spent_when_the_results_are_no_file_that_can_be_made(self) -> None:
        folder = Path(make_suite(self.root))
        results = folder / "results.jsonl"
        full, shut, gone = (self.root / name for name in ("full", "shut", "gone"))
        full.mkdir(mode=0o555)
        shut.mkdir(mode=0o666)
        elsewhere = [folder / "results.jsonl" for folder in (full, shut, gone)]
        for target in (*elsewhere, results, Path(os.devnull)):
            results.symlink_to(target)
            with self.subTest(target):
                self.assert_costs_nothing(folder)
            results.unlink()
        results.mkdir()
        self.assert_costs_nothing(folder)

    def test_nothing_is_spent_when_there_is_no_place_for_the_answers(self) -> None:
        folder = make_suite(self.root)
        (self.state / "answers").mkdir(parents=True)
        (self.state / "answers").chmod(0o555)
        with self.assertRaises(PermissionError):
            self.run_suites(folder)
        self.assertEqual(self.reserved(), [])

    def test_a_run_refused_by_the_budget_leaves_no_folder_behind(self) -> None:
        folder = make_suite(self.root)
        with self.assertRaises(ledger.OverBudget):
            self.run_suites(folder, budget=3)
        self.assertFalse((self.state / "answers").exists())
        self.run_suites(folder, budget=4)
        with self.assertRaises(ledger.OverBudget):
            self.run_suites(folder, budget=7)
        self.assertEqual(len(list((self.state / "answers").glob("*/*"))), 1)

    def test_nothing_is_spent_on_a_suite_with_a_misspelled_cover(self) -> None:
        folder = make_suite(self.root, settings={"covers": ["../skil"]})
        with self.assertRaisesRegex(SuiteError, r"covers names \.\./skil, which does not exist"):
            self.run_suites(folder)
        self.assertEqual(self.reserved(), [])


class TestResolve(FolderCase):
    def test_a_command_that_cannot_be_run(self) -> None:
        for command, words in (
            (None, 'no model command; set "command" in suite.json or pass --cmd'),
            ("   ", 'no model command; set "command" in suite.json or pass --cmd'),
            (
                "llm -m {model}",
                "the command uses {model} but no model is set; "
                'set "model" in suite.json or pass --model',
            ),
            ("llm 'unclosed", "the command cannot be parsed (No closing quotation)"),
        ):
            folder = make_suite(self.root)
            with self.subTest(command), self.assertRaises(SuiteError) as caught:
                runner.resolve(load(folder), command, None, None)
            self.assertEqual(str(caught.exception), f"suite {folder}: {words}")

    def test_command_line_overrides_win(self) -> None:
        settings = {"command": "llm -m {model}", "model": "a", "runs": 5}
        suite = load(make_suite(self.root, settings=settings))
        own = runner.resolve(suite, None, None, None)
        self.assertEqual((own["argv"], own["runs"]), (["llm", "-m", "a"], 5))
        given = runner.resolve(suite, None, "b", 2)
        self.assertEqual((given["argv"], given["runs"]), (["llm", "-m", "b"], 2))
        self.assertEqual(runner.resolve(suite, "cat", None, None)["argv"], ["cat"])

    def test_the_models_name_stays_one_word(self) -> None:
        suite = load(make_suite(self.root))
        for command, model, words in (
            ("ask {model} now", "large one", ["ask", "large one", "now"]),
            ("ask 'my {model}'", "large one", ["ask", "my large one"]),
            ("ask --model={model}", "sam's own", ["ask", "--model=sam's own"]),
        ):
            with self.subTest(command):
                self.assertEqual(runner.resolve(suite, command, model, None)["argv"], words)


if __name__ == "__main__":
    unittest.main()
