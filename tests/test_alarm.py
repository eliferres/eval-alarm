from __future__ import annotations

import unittest
from pathlib import Path

from helpers import FolderCase, make_suite, write

from eval_alarm.alarm import Record, judge, usable, verify
from eval_alarm.suite import DEFAULTS, fingerprint, load

CFG = DEFAULTS["alarm"]  # window 5, min_baseline 3, drop 0.05, slide 0.10, spread 0.10


def rec(mean: float | None, spread: float | None = None, failed: int = 0) -> Record:
    return {"mean": mean, "spread": spread, "failed": failed}


class TestJudge(unittest.TestCase):
    def test_no_records(self) -> None:
        self.assertEqual(judge("s", [], CFG)["lines"], ["s: no runs yet"])

    def test_baseline_building_never_alarms(self) -> None:
        verdict = judge("s", [rec(0.9), rec(0.9), rec(0.1)], CFG)
        self.assertEqual(verdict["status"], "baseline building")
        self.assertEqual(verdict["lines"], ["s: baseline building (2 of 3 runs), mean 0.10"])

    def test_steady(self) -> None:
        records = [rec(0.9, 0.1), rec(0.8, 0.1), rec(0.85, 0.0), rec(0.82, 0.05)]
        verdict = judge("s", records, CFG)
        self.assertEqual(verdict["lines"], ["s: steady, mean 0.82 (last 3 runs: 0.80 to 0.90)"])

    def test_drop_below_the_lowest_earlier_run(self) -> None:
        verdict = judge("s", [rec(0.8), rec(0.8), rec(0.82), rec(0.74)], CFG)
        self.assertEqual(verdict["alarms"], ["DROP"])
        self.assertEqual(verdict["lines"], ["ALARM s DROP: mean 0.74, lowest of last 3 was 0.80"])

    def test_exactly_the_margin_is_no_alarm(self) -> None:
        # Counted in answers, each of these moves by the margin and no more. Rounded to four places,
        # as a run stores them, they move a little further: 0.9688 - 0.9187 is 0.0501.
        def share(answers: int, of: int) -> float:
            return round(answers / of, 4)

        for rule, records in (
            ("DROP", [rec(share(right, 160)) for right in (155, 155, 155, 147)]),
            ("SLIDE", [rec(share(right, 36)) for right in (29, 27, 31, 25, 31, 25)]),
            ("WIDER", [rec(0.8, share(split, 160)) for split in (107, 107, 107, 123)]),
            # Ten cases of six checks go from 0.35 to 0.45, each score of theirs rounded as well.
            ("WIDER", [*[rec(0.8, 0.3499)] * 3, rec(0.8, 0.4501)]),
        ):
            with self.subTest(rule):
                self.assertEqual(judge("s", records, CFG)["status"], "steady")

    def test_a_little_more_than_the_margin_is_an_alarm(self) -> None:
        for rule, records in (
            ("DROP", [*[rec(0.8)] * 3, rec(0.7496)]),
            ("SLIDE", [rec(0.7), rec(0.9), rec(0.8), rec(0.6996)]),
            ("WIDER", [*[rec(0.8, 0.1)] * 3, rec(0.8, 0.2004)]),
        ):
            with self.subTest(rule):
                self.assertEqual(judge("s", records, CFG)["alarms"], [rule])

    def test_slide_below_the_average_without_breaking_the_floor(self) -> None:
        verdict = judge("s", [rec(1.0), rec(1.0), rec(0.6), rec(0.62)], CFG)
        self.assertEqual(verdict["alarms"], ["SLIDE"])
        self.assertEqual(verdict["lines"], ["ALARM s SLIDE: mean 0.62, average of last 3 was 0.87"])

    def test_wider_spread(self) -> None:
        records = [rec(0.9, 0.05), rec(0.9, 0.1), rec(0.9, 0.0), rec(0.9, 0.25)]
        verdict = judge("s", records, CFG)
        self.assertEqual(verdict["alarms"], ["WIDER"])
        self.assertEqual(
            verdict["lines"], ["ALARM s WIDER: spread 0.25, widest of last 3 was 0.10"]
        )

    def test_one_run_can_break_every_rule(self) -> None:
        verdict = judge("s", [*[rec(0.9, 0.0)] * 3, rec(0.3, 0.6)], CFG)
        self.assertEqual(verdict["alarms"], ["DROP", "SLIDE", "WIDER"])
        self.assertEqual((verdict["status"], verdict["finding"]), ("alarm", True))

    def test_a_suite_read_once_never_alarms_on_spread(self) -> None:
        verdict = judge("s", [*[rec(0.9)] * 3, rec(0.9, 0.9)], CFG)
        self.assertEqual(verdict["status"], "steady")
        self.assertNotIn("widest_spread", verdict)

    def test_a_spread_needs_as_many_runs_as_a_mean(self) -> None:
        verdict = judge("s", [rec(0.9), rec(0.9, 0.0), rec(0.9, 0.0), rec(0.9, 0.9)], CFG)
        self.assertEqual(verdict["status"], "steady")

    def test_only_the_window_counts(self) -> None:
        # A bad run six back has left the window of five, so 0.5 is a drop.
        history = [rec(0.4), *[rec(0.9)] * 5, rec(0.5)]
        self.assertIn("DROP", judge("s", history, CFG)["alarms"])

    def test_a_wholly_failed_latest_run_is_incomplete_not_a_drop(self) -> None:
        verdict = judge("s", [*[rec(0.9)] * 3, rec(None, failed=6)], CFG)
        self.assertEqual(
            (verdict["status"], verdict["alarms"], verdict["finding"]), ("incomplete", [], True)
        )
        self.assertEqual(verdict["lines"], ["INCOMPLETE s: 6 calls failed; nothing was scored"])

    def test_a_partly_failed_run_is_incomplete_even_when_its_mean_looks_fine(self) -> None:
        verdict = judge("s", [*[rec(1.0)] * 3, rec(1.0, failed=9)], CFG)
        self.assertEqual((verdict["status"], verdict["finding"]), ("incomplete", True))
        self.assertEqual(
            verdict["lines"], ["INCOMPLETE s: 9 calls failed; mean 1.00 is not compared"]
        )

    def test_runs_with_any_failure_stay_out_of_the_baseline(self) -> None:
        records = [rec(0.9), rec(0.9, failed=1), rec(None, failed=6), rec(0.9), rec(0.9)]
        self.assertEqual(judge("s", records, CFG)["status"], "baseline building")

    def test_a_clean_steady_run_is_no_finding(self) -> None:
        self.assertFalse(judge("s", [rec(0.9)] * 4, CFG)["finding"])


class TestUsable(unittest.TestCase):
    def test_records_with_unreadable_numbers_are_left_out(self) -> None:
        rows: list[dict[str, object]] = [
            {"mean": "high"},
            {"mean": True},
            {"mean": float("nan")},
            {"mean": 90},
            {"mean": -0.1},
            {"mean": 0.9, "spread": "0"},
            {"mean": 0.9, "spread": 1.5},
            {"mean": 0.9, "failed": "0"},
            {"mean": 0.9, "failed": -1},
            {"mean": 0.9, "failed": None},
        ]
        for row in rows:
            with self.subTest(row):
                self.assertEqual(usable([row]), [])

    def test_what_a_record_leaves_out_is_no_error(self) -> None:
        rows: list[dict[str, object]] = [{"mean": 0.9}, {"mean": 1, "spread": None}, {}]
        self.assertEqual(usable(rows), rows)


class TestVerify(FolderCase):
    def setUp(self) -> None:
        super().setUp()
        self.prompt = write(self.root / "prompts" / "p.md", "Label: {{case}}")
        write(self.root / "prompts" / "extra.md", "notes")
        settings = {"prompt": "../prompts/p.md", "covers": ["../prompts"]}
        self.folder = Path(make_suite(self.root, settings=settings))
        self.suite = load(str(self.folder))
        self.scored: Record = {"mean": 1.0, "covers": fingerprint(self.suite)}

    def test_unchanged_files_are_current(self) -> None:
        verdict = verify(self.suite, [self.scored])
        self.assertEqual(verdict["lines"], ["sentiment: current (7 covered files unchanged)"])

    def test_an_edit_is_stale_and_named(self) -> None:
        write(self.prompt, "Classify: {{case}}")
        verdict = verify(self.suite, [self.scored])
        self.assertEqual(verdict["status"], "stale")
        self.assertEqual(verdict["changed"], [str(self.prompt)])
        self.assertEqual(
            verdict["lines"],
            [f"STALE sentiment: changed {self.prompt}", f"re-score: eval-alarm run {self.folder}"],
        )

    def test_an_edited_case_is_stale(self) -> None:
        case = self.folder / "cases" / "praise" / "expected.json"
        write(case, '{"scorer": "exact", "expected": "neutral"}')
        self.assertEqual(verify(self.suite, [self.scored])["changed"], [str(case)])

    def test_added_and_removed_files_are_stale(self) -> None:
        old, new = self.prompt.with_name("extra.md"), self.prompt.with_name("new.md")
        old.unlink()
        write(new, "x")
        verdict = verify(self.suite, [self.scored])
        self.assertEqual((verdict["added"], verdict["removed"]), ([str(new)], [str(old)]))
        self.assertEqual(
            verdict["lines"][:2],
            [f"STALE sentiment: added {new}", f"STALE sentiment: removed {old}"],
        )

    def test_a_run_with_failed_calls_does_not_vouch_for_the_files(self) -> None:
        write(self.prompt, "Classify: {{case}}")
        for mean, failed in ((None, 2), (1.0, 1)):
            later: Record = {"mean": mean, "failed": failed, "covers": fingerprint(self.suite)}
            with self.subTest(mean=mean, failed=failed):
                self.assertEqual(verify(self.suite, [self.scored, later])["status"], "stale")

    def test_never_scored(self) -> None:
        for records in ([], [rec(None, failed=2)], [rec(1.0)]):
            with self.subTest(records):
                verdict = verify(self.suite, records)
                self.assertEqual(verdict["status"], "never scored")
                self.assertEqual(
                    verdict["lines"][0], "STALE sentiment: no run has scored every call yet"
                )

    def test_the_command_to_re_score_can_be_pasted(self) -> None:
        folder = make_suite(self.root / "my evals")
        lines = verify(load(folder), [])["lines"]
        self.assertEqual(lines[-1], f"re-score: eval-alarm run '{folder}'")


if __name__ == "__main__":
    unittest.main()
