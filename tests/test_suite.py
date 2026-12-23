from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from helpers import FolderCase, exact_cases, make_suite, write

from eval_alarm.suite import SuiteError, load


class TestLoad(FolderCase):
    def assert_refused(self, folder: str, words: str) -> None:
        with self.assertRaises(SuiteError) as caught:
            load(folder)
        self.assertIn(words, str(caught.exception))

    def test_a_suite_without_suite_json_takes_the_defaults(self) -> None:
        suite = load(make_suite(self.root))
        self.assertEqual(suite["name"], "sentiment")
        self.assertEqual([case["name"] for case in suite["cases"]], ["praise", "refund"])
        self.assertEqual(suite["cases"][0]["prompt"], "I love it")
        self.assertEqual(suite["settings"]["runs"], 3)
        self.assertEqual(suite["covers"], ["cases"])

    def test_the_template_wraps_each_case_and_is_covered_by_default(self) -> None:
        write(self.root / "prompts" / "label.md", "Label this:\n{{case}}\n")
        suite = load(make_suite(self.root, settings={"prompt": "../prompts/label.md"}))
        self.assertEqual(suite["cases"][0]["prompt"], "Label this:\nI love it\n")
        self.assertEqual(suite["covers"], ["../prompts/label.md", "cases", "suite.json"])

    def test_covers_replaces_the_template_and_never_the_suites_own_files(self) -> None:
        write(self.root / "p.md", "{{case}}")
        settings = {"prompt": "../p.md", "covers": ["../skill", "cases"]}
        suite = load(make_suite(self.root, settings=settings))
        self.assertEqual(suite["covers"], ["../skill", "cases", "suite.json"])

    def test_the_current_folder_has_the_name_it_has_elsewhere(self) -> None:
        before = Path.cwd()
        self.addCleanup(os.chdir, before)
        os.chdir(make_suite(self.root))
        self.assertEqual(
            (load(".")["name"], load("./cases/..")["name"]), ("sentiment", "sentiment")
        )

    def test_a_template_that_cannot_be_used(self) -> None:
        write(self.root / "plain.md", "Label this.\n")
        (self.root / "latin.md").write_bytes(b"{{case}} \xe9")
        for prompt, words in (
            ("../plain.md", "suite.json: prompt ../plain.md has no {{case}} placeholder"),
            ("../latin.md", "suite.json: prompt ../latin.md is not UTF-8 text"),
            ("../gone.md", "suite.json: prompt ../gone.md cannot be read"),
            ("../a\0b.md", "suite.json: prompt ../a\0b.md cannot be read"),
        ):
            with self.subTest(prompt):
                self.assert_refused(make_suite(self.root, settings={"prompt": prompt}), words)

    def test_settings_that_cannot_be_used(self) -> None:
        folder = make_suite(self.root)
        config = Path(folder, "suite.json")
        for text, words in (
            ('{"rnus": 3}', "suite.json: unknown setting rnus"),
            ('{"runs": 0}', "suite.json: runs must be a whole number, 1 or more"),
            ('{"alarm": {"window": 2, "min_baseline": 3}}', "min_baseline not above window"),
            ("{runs: 3", "suite.json is not valid JSON (Expecting property name"),
            ('{"alarm": {"drop_margin": NaN}}', "is not valid JSON (NaN is not a JSON value)"),
            ("[" * 200_000, "suite.json is not valid JSON (it is nested too deeply)"),
        ):
            with self.subTest(text[:40]):
                write(config, text)
                self.assert_refused(folder, words)

    def test_a_suite_json_that_cannot_be_read_never_falls_back_to_the_defaults(self) -> None:
        folder = make_suite(self.root)
        config = Path(folder, "suite.json")
        config.symlink_to(self.root / "gone.json")
        self.assert_refused(folder, "suite.json cannot be read (No such file or directory)")
        config.unlink()
        config.mkdir()
        self.assert_refused(folder, "suite.json cannot be read (Is a directory)")

    def test_a_folder_that_is_no_suite(self) -> None:
        self.assert_refused(str(self.root / "gone"), "gone is not a folder")
        (self.root / "empty").mkdir()
        self.assert_refused(str(self.root / "empty"), "empty has no cases (expected ")
        write(self.root / "loose" / "cases" / "notes.md", "a file is no case")
        self.assert_refused(str(self.root / "loose"), "has no cases")

    def test_a_case_that_cannot_be_used_is_named(self) -> None:
        for name, text, expected, words in (
            ("vibes", b"x", b'{"scorer": "vibes"}', "expected.json: scorer must be one of"),
            ("listed", b"x", b'{"scorer": ["exact"]}', "expected.json: scorer must be one of"),
            ("broken", b"x", b"{", "expected.json is not valid JSON"),
            ("latin", b"\xff\xfe", b"{}", "latin: prompt.md is not UTF-8 text"),
            ("unasked", None, b"{}", "unasked has no readable prompt.md"),
            ("unjudged", b"x", None, "expected.json cannot be read (No such file or directory)"),
            ("a b", b"x", b"{}", "a b needs a plain name (letters, digits, . _ -)"),
            ("a\n", b"x", b"{}", "a\n needs a plain name (letters, digits, . _ -)"),
            ("node_modules", b"x", b"{}", "another name: no node_modules folder is covered"),
        ):
            folder = self.root / f"suite-{name}"
            case = folder / "cases" / name
            case.mkdir(parents=True)
            for file, content in (("prompt.md", text), ("expected.json", expected)):
                if content is not None:
                    (case / file).write_bytes(content)
            with self.subTest(name):
                self.assert_refused(str(folder), os.path.join("cases", name))
                self.assert_refused(str(folder), words)

    def test_a_pipe_in_place_of_a_file_is_refused_and_not_waited_for(self) -> None:
        write(self.root / "p.md", "{{case}}")
        folder = Path(make_suite(self.root, settings={"prompt": "../p.md"}))
        case = folder / "cases" / "praise"
        for path, words in (
            (case / "prompt.md", "praise has no readable prompt.md"),
            (case / "expected.json", "expected.json cannot be read (Is a named pipe)"),
            (self.root / "p.md", "suite.json: prompt ../p.md cannot be read"),
            (folder / "suite.json", "suite.json cannot be read (Is a named pipe)"),
        ):
            kept = path.read_text(encoding="utf-8")
            path.unlink()
            os.mkfifo(path)
            with self.subTest(path.name):
                self.assert_refused(str(folder), words)
            path.unlink()
            write(path, kept)

    def test_a_prompt_is_taken_as_it_is_with_its_line_ends(self) -> None:
        folder = make_suite(self.root)
        text = "one\r\ntwo\rthree\n\n"
        Path(folder, "cases", "praise", "prompt.md").write_bytes(text.encode())
        self.assertEqual(load(folder)["cases"][0]["prompt"], text)

    def test_margins_finer_than_one_answer_are_warned_about(self) -> None:
        # 2 cases x 3 runs: one answer moves the mean by 1/6, and one case's spread moves the
        # suite's spread by 1/2.
        suite = load(make_suite(self.root))
        self.assertEqual(
            suite["warnings"],
            [
                "sentiment: drop_margin 0.05 is below one answer's weight on the mean "
                "(1/6 = 0.17), so one wrong answer can raise DROP",
                "sentiment: slide_margin 0.10 is below one answer's weight on the mean "
                "(1/6 = 0.17), so one wrong answer can raise SLIDE",
                "sentiment: spread_margin 0.10 is below one case's weight on the spread "
                "(1/2 = 0.50), so one wrong answer can raise WIDER",
            ],
        )

    def test_a_suite_big_enough_for_its_margins_loads_quietly(self) -> None:
        self.assertEqual(load(make_suite(self.root, cases=exact_cases(10)))["warnings"], [])

    def test_a_suite_read_once_is_not_warned_about_its_spread(self) -> None:
        margins = {"drop_margin": 0.5, "slide_margin": 0.5, "spread_margin": 0}
        folder = make_suite(self.root, settings={"runs": 1, "alarm": margins})
        self.assertEqual(load(folder)["warnings"], [])

    def test_a_case_keeps_its_expected_json_as_written(self) -> None:
        folder = make_suite(self.root)
        text = Path(folder, "cases", "praise", "expected.json").read_text(encoding="utf-8")
        self.assertEqual(load(folder)["cases"][0]["expected"], json.loads(text))


if __name__ == "__main__":
    unittest.main()
