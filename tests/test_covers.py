from __future__ import annotations

import hashlib
import os
import unittest
from pathlib import Path

from helpers import FolderCase, make_suite, write

from eval_alarm.covers import fingerprint
from eval_alarm.suite import SuiteError, load


class TestFingerprint(FolderCase):
    def setUp(self) -> None:
        super().setUp()
        self.skill = self.root / "skill"
        write(self.skill / "SKILL.md", "one")
        write(self.skill / "refs" / "a.md", "two")
        write(self.root / "notes.md", "three")
        self.folder = make_suite(self.root, settings={"covers": ["../skill", "../notes.md"]})

    def prints(self) -> dict[str, str]:
        return fingerprint(load(self.folder))

    def outside(self) -> list[str]:
        """The covered files that are not the suite's own."""
        return [path for path in self.prints() if path.startswith("..")]

    def test_folders_expand_to_their_files(self) -> None:
        self.assertEqual(self.outside(), ["../skill/SKILL.md", "../skill/refs/a.md", "../notes.md"])

    def test_a_print_is_the_sha256_of_the_files_bytes(self) -> None:
        write(self.root / "notes.md", "three\r\n" * 400_000)
        want = hashlib.sha256((self.root / "notes.md").read_bytes()).hexdigest()
        self.assertEqual(self.prints()["../notes.md"], want)

    def test_a_folder_reads_the_same_with_a_slash_at_the_end(self) -> None:
        bare, slashed = (
            fingerprint({"dir": self.folder, "covers": [entry]})
            for entry in ("../skill", "../skill/")
        )
        self.assertEqual(list(bare), ["../skill/SKILL.md", "../skill/refs/a.md"])
        self.assertEqual(bare, slashed)

    def test_the_cases_and_suite_json_are_always_covered(self) -> None:
        self.assertIn("cases/praise/expected.json", self.prints())
        self.assertIn("suite.json", self.prints())

    def test_hidden_files_and_tool_folders_are_left_out(self) -> None:
        before = self.prints()
        write(Path(self.folder, "cases", "praise", ".DS_Store"), "finder")
        write(self.skill / ".SKILL.md.swp", "editor")
        write(self.skill / ".cache" / "x", "tool")
        write(self.skill / "__pycache__" / "x.pyc", "tool")
        write(self.skill / "node_modules" / "x" / "index.js", "tool")
        self.assertEqual(self.prints(), before)

    def test_a_suite_inside_a_covered_folder_leaves_out_what_a_run_writes(self) -> None:
        self.folder = make_suite(self.root, "inner", settings={"covers": [".."]})
        before = self.prints()
        write(Path(self.folder, "results.jsonl"), '{"mean": 1.0}\n')
        write(self.state / "answers" / "inner-1" / "t" / "praise-r1.txt", "positive")
        write(self.state / "budget.jsonl", "{}\n")
        self.assertEqual(self.prints(), before)

    def test_suites_that_share_a_covered_folder_leave_out_each_others_results(self) -> None:
        for name in ("a", "b"):
            make_suite(self.skill / "evals", name)
        before = self.prints()
        write(self.skill / "evals" / "a" / "results.jsonl", '{"mean": 1.0}\n')
        write(self.skill / "evals" / "b" / "results.jsonl", '{"mean": 1.0}\n')
        self.assertEqual(self.prints(), before)

    def test_a_results_file_that_belongs_to_no_suite_is_covered(self) -> None:
        write(self.skill / "refs" / "results.jsonl", '{"example": 1}\n')
        self.assertIn("../skill/refs/results.jsonl", self.prints())

    def test_a_link_to_the_suites_own_results_is_left_out(self) -> None:
        results = write(Path(self.folder, "results.jsonl"), "")
        (self.skill / "history.jsonl").symlink_to(results)
        self.assertNotIn("../skill/history.jsonl", self.prints())

    def test_a_dangling_link_is_named_as_a_link(self) -> None:
        link = Path(self.folder, "cases", "praise", "notes.md")
        link.symlink_to(self.root / "gone.md")
        with self.assertRaises(SuiteError) as caught:
            self.prints()
        words = f"{link} is a link to {self.root / 'gone.md'}, which does not exist"
        self.assertEqual(str(caught.exception), words)

    def test_an_edit_changes_only_that_file(self) -> None:
        before = self.prints()
        write(self.skill / "refs" / "a.md", "two, edited")
        after = self.prints()
        changed = [path for path in before if before[path] != after[path]]
        self.assertEqual(changed, ["../skill/refs/a.md"])

    def test_an_edit_inside_a_linked_folder_changes_the_fingerprint(self) -> None:
        write(self.root / "shared" / "tone.md", "calm")
        (self.skill / "shared").symlink_to(self.root / "shared")
        before = self.prints()
        self.assertIn("../skill/shared/tone.md", before)
        write(self.root / "shared" / "tone.md", "brisk")
        self.assertNotEqual(self.prints(), before)

    def test_a_link_back_to_its_own_parent_does_not_loop(self) -> None:
        before = self.outside()
        (self.skill / "refs" / "up").symlink_to(self.skill)
        self.assertEqual(self.outside(), before)

    def test_a_folder_that_cannot_be_opened_is_an_error(self) -> None:
        locked = self.skill / "private"
        write(locked / "b.md", "an edit here must not pass unseen")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        for strict in (True, False):
            with self.subTest(strict=strict), self.assertRaises(PermissionError) as caught:
                fingerprint(load(self.folder), strict=strict)
            self.assertIn("private", str(caught.exception.filename))

    def test_a_pipe_in_a_covered_folder_is_left_out(self) -> None:
        before = self.prints()
        os.mkfifo(self.skill / "refs" / "pipe")
        self.assertEqual(self.prints(), before)

    def test_a_cover_that_names_nothing_is_refused_before_a_run_and_absent_for_verify(self) -> None:
        (self.root / "notes.md").unlink()
        suite = load(self.folder)
        with self.assertRaisesRegex(
            SuiteError, r"covers names \.\./notes\.md, which does not exist"
        ):
            fingerprint(suite)
        self.assertNotIn("../notes.md", fingerprint(suite, strict=False))

    def test_a_covered_folder_with_no_file_in_it_is_refused_before_a_run(self) -> None:
        (self.root / "empty").mkdir()
        suite = load(make_suite(self.root, settings={"covers": ["../empty"]}))
        with self.assertRaisesRegex(SuiteError, r"\.\./empty, which holds no file to compare"):
            fingerprint(suite)


if __name__ == "__main__":
    unittest.main()
