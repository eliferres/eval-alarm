from __future__ import annotations

import unittest

from eval_alarm.scorers import score, validate


class TestExact(unittest.TestCase):
    def test_trimmed_answer_equal_to_expected_scores_one(self) -> None:
        self.assertEqual(score("  positive\n", {"scorer": "exact", "expected": "positive"}), 1.0)

    def test_any_of_a_list_is_accepted(self) -> None:
        expected = {"scorer": "exact", "expected": ["PASS", " OK "]}
        self.assertEqual(score("OK", expected), 1.0)
        self.assertEqual(score("FAIL", expected), 0.0)

    def test_a_chatty_answer_around_the_right_word_scores_zero(self) -> None:
        answer = "It is positive."
        self.assertEqual(score(answer, {"scorer": "exact", "expected": "positive"}), 0.0)

    def test_case_is_kept_unless_ignore_case(self) -> None:
        expected = {"scorer": "exact", "expected": "positive"}
        self.assertEqual(score("Positive", expected), 0.0)
        self.assertEqual(score("Positive", {**expected, "ignore_case": True}), 1.0)


class TestContains(unittest.TestCase):
    def test_score_is_the_share_of_strings_found(self) -> None:
        expected = {"scorer": "contains", "expected": ["refund", "sorry", "tracking"]}
        self.assertEqual(score("We are sorry; a refund is on its way.", expected), 0.6667)

    def test_ignore_case(self) -> None:
        expected = {"scorer": "contains", "expected": "NEGATIVE", "ignore_case": True}
        self.assertEqual(score("this one reads negative to me", expected), 1.0)


class TestRegex(unittest.TestCase):
    def test_patterns_and_must_not_count_as_one_check_each(self) -> None:
        expected = {
            "scorer": "regex",
            "patterns": [r"VERDICT: (PASS|FAIL)$", r"line \d+"],
            "must_not": [r"as an AI"],
        }
        self.assertEqual(score("Bug on line 4.\nVERDICT: FAIL\n", expected), 1.0)
        loose = {**expected, "ignore_case": True}
        self.assertEqual(score("As an AI:\nVERDICT: FAIL", loose), 0.3333)

    def test_anchors_hold_the_whole_answer_not_one_line(self) -> None:
        expected = {"scorer": "regex", "patterns": [r"^VERDICT: PASS$"]}
        self.assertEqual(score("VERDICT: PASS\n", expected), 1.0)
        answer = "Looks fine.\nVERDICT: PASS\nActually VERDICT: FAIL"
        self.assertEqual(score(answer, expected), 0.0)

    def test_an_inline_flag_asks_for_per_line_matching(self) -> None:
        expected = {"scorer": "regex", "patterns": [r"(?m)^## Summary$"]}
        self.assertEqual(score("intro\n## Summary\nbody", expected), 1.0)


class TestJson(unittest.TestCase):
    def setUp(self) -> None:
        self.expected = {
            "scorer": "json",
            "shape": {"label": "string", "confidence": "number"},
            "fields": {"label": "negative"},
        }

    def test_every_check_passing_scores_one(self) -> None:
        self.assertEqual(score('{"label": "negative", "confidence": 0.9}', self.expected), 1.0)

    def test_a_single_fenced_block_is_unwrapped(self) -> None:
        body = '{"label": "negative", "confidence": 1}'
        for fenced in (
            f"```json\n{body}\n```",
            f"```\n{body}\n```",
            f"```json\r\n{body}\r\n```\r\n",
        ):
            with self.subTest(fenced):
                self.assertEqual(score(fenced, self.expected), 1.0)

    def test_prose_around_a_fenced_block_is_not_json(self) -> None:
        self.assertEqual(score("Here you are:\n```json\n{}\n```", {"scorer": "json"}), 0.0)

    def test_wrong_type_and_wrong_value_each_cost_a_share(self) -> None:
        self.assertEqual(
            score('{"label": "positive", "confidence": "high"}', self.expected), 0.3333
        )

    def test_a_missing_key_costs_every_check_on_it(self) -> None:
        self.assertEqual(score('{"confidence": 1}', self.expected), 0.3333)
        self.assertEqual(score("{}", {"scorer": "json", "fields": {"error": None}}), 0.0)

    def test_every_type_a_shape_can_ask_for(self) -> None:
        values = {
            "string": '"a"',
            "number": "1.5",
            "integer": "2",
            "boolean": "true",
            "array": "[]",
            "object": "{}",
            "null": "null",
        }
        for kind in values:
            fits = {
                other
                for other, value in values.items()
                if score(f'{{"k": {value}}}', {"scorer": "json", "shape": {"k": kind}})
            }
            with self.subTest(kind):
                self.assertEqual(fits, {"number", "integer"} if kind == "number" else {kind})

    def test_a_boolean_is_not_a_number(self) -> None:
        self.assertEqual(score('{"label": "negative", "confidence": true}', self.expected), 0.6667)

    def test_a_boolean_field_does_not_equal_a_number(self) -> None:
        for answer, fields, wanted in (
            ('{"ok": 1}', {"ok": True}, 0.0),
            ('{"n": true}', {"n": 1}, 0.0),
            ('{"n": [true]}', {"n": [1]}, 0.0),
            ('{"n": 1.0, "ok": true}', {"n": 1, "ok": True}, 1.0),
        ):
            with self.subTest(answer):
                self.assertEqual(score(answer, {"scorer": "json", "fields": fields}), wanted)

    def test_an_answer_that_is_not_json_scores_zero(self) -> None:
        for answer in ("The label is negative.", "", "NaN", '{"label": NaN}', "[" * 200_000):
            with self.subTest(answer[:20]):
                self.assertEqual(score(answer, {"scorer": "json"}), 0.0)

    def test_json_that_is_no_object_fails_every_check(self) -> None:
        self.assertEqual(score('["negative"]', self.expected), 0.0)

    def test_no_checks_means_any_valid_json(self) -> None:
        self.assertEqual(score("[1, 2]", {"scorer": "json"}), 1.0)


REFUSED: list[tuple[object, str]] = [
    (["exact"], "it is not a JSON object"),
    ({}, "scorer must be one of contains, exact, json, regex"),
    ({"scorer": "vibes"}, "scorer must be one of contains, exact, json, regex"),
    ({"scorer": ["exact"]}, "scorer must be one of contains, exact, json, regex"),
    ({"scorer": {}}, "scorer must be one of contains, exact, json, regex"),
    ({"scorer": "exact"}, "expected is empty, so nothing would be scored"),
    ({"scorer": "contains", "expected": []}, "expected is empty, so nothing would be scored"),
    ({"scorer": "exact", "expected": 1}, "expected must be a string or a list of strings"),
    ({"scorer": "exact", "expected": ["a", 1]}, "expected must be a string or a list of strings"),
    (
        {"scorer": "contains", "expected": ["refund", ""]},
        "expected holds an empty string, which every answer contains",
    ),
    (
        {"scorer": "exact", "expected": "a", "ignore_case": "yes"},
        "ignore_case must be true or false",
    ),
    (
        {"scorer": "regex", "patterns": ["a"], "ignore_case": 1},
        "ignore_case must be true or false",
    ),
    ({"scorer": "regex"}, "patterns and must_not are both empty, so nothing would be scored"),
    ({"scorer": "regex", "patterns": [1]}, "patterns must be a string or a list of strings"),
    (
        {"scorer": "json", "shape": {"a": "float"}},
        "shape must map keys to one of string, number, integer, boolean, array, object, null",
    ),
    (
        {"scorer": "json", "shape": {"a": ["string"]}},
        "shape must map keys to one of string, number, integer, boolean, array, object, null",
    ),
    (
        {"scorer": "json", "shape": ["a"]},
        "shape must map keys to one of string, number, integer, boolean, array, object, null",
    ),
    ({"scorer": "json", "fields": ["a"]}, "fields must be an object of expected values"),
    ({"scorer": "json", "field": {"a": 1}}, "unknown json setting field"),
    ({"scorer": "json", "ignore_case": True}, "unknown json setting ignore_case"),
    (
        {"scorer": "exact", "patterns": ["a"], "expect": "a"},
        "unknown exact setting expect, patterns",
    ),
]


class TestValidate(unittest.TestCase):
    def test_every_refusal_names_the_problem(self) -> None:
        for expected, words in REFUSED:
            with self.subTest(expected), self.assertRaises(ValueError) as caught:
                validate(expected)
            self.assertEqual(str(caught.exception), words)

    def test_regex_that_does_not_compile(self) -> None:
        deep = "(" * 5000 + "a" + ")" * 5000
        for pattern in ("(", "a{99999999999999999999}", deep):
            with self.subTest(pattern[:9]), self.assertRaisesRegex(ValueError, "does not compile"):
                validate({"scorer": "regex", "patterns": [pattern]})

    def test_a_pattern_that_matches_anything_is_refused(self) -> None:
        for settings in (
            {"patterns": [".*"]},
            {"must_not": ["x?"]},
            {"patterns": "a|"},
            {"patterns": r"(?s)^.*$"},
            {"patterns": r"[\s\S]*"},
            {"patterns": r"^(.{0,80}\n?)*$"},
            {"patterns": "[^\u2014]*"},
        ):
            with self.subTest(settings), self.assertRaisesRegex(ValueError, "matches any answer"):
                validate({"scorer": "regex", **settings})

    def test_a_pattern_that_rejects_some_answers_is_accepted(self) -> None:
        for pattern, rejected in (
            (r"^.{0,280}$", "x" * 281),
            (r"(?s)^.{0,10000}$", "x" * 10_001),
            (r"^(.*\n){0,9}.*$", "x\n" * 10 + "x"),
            (r"^(\S+\s*){0,50}$", "x " * 51),
            (r"^(.{0,80}\n)*.{0,80}$", "x" * 81),
            (r"^[\x00-\x7F]*$", "caf\u00e9"),
            (r"^[^\u2014]*$", "one \u2014 two"),
            (r"^\D*$", "7"),
            (r"^[^{}]*$", "{}"),
            (r"^[^\t]*$", "a\tb"),
            (r"^[^\r]*$", "a\rb"),
            ("^[^\u201c\u201d]*$", "\u201cso\u201d"),
            (r"^[^\u201c\u201d]*$", "\u201cso\u201d"),
            (r"^[^\xa3]*$", "\u00a35"),
            (r"(?s)^(?!.*\U0001f680).*$", "up \U0001f680"),
            (r"^[A-Za-z :]*$", "why?"),
            (r"(?s)^(?!.*refund).*$", "a refund"),
            (r"(?s)^(?!.*\bsorry\b).*$", "so sorry"),
        ):
            with self.subTest(pattern):
                expected = {"scorer": "regex", "patterns": [pattern]}
                validate(expected)
                self.assertEqual([score(text, expected) for text in ("ok", rejected)], [1.0, 0.0])

    def test_every_scorer_takes_all_its_settings_and_a_description(self) -> None:
        for expected in (
            {"scorer": "contains", "expected": "a", "ignore_case": True},
            {"scorer": "exact", "expected": "a", "ignore_case": True},
            {"scorer": "json", "shape": {"a": "string"}, "fields": {"a": "b"}},
            {"scorer": "regex", "patterns": "a", "must_not": "b", "ignore_case": True},
        ):
            with self.subTest(expected):
                validate({**expected, "description": "why this case is here"})

    def test_a_blank_answer_check_is_accepted(self) -> None:
        expected = {"scorer": "regex", "must_not": [r"^\s*$"]}
        validate(expected)
        self.assertEqual(score("   \n", expected), 0.0)
        self.assertEqual(score("VERDICT: PASS", expected), 1.0)


if __name__ == "__main__":
    unittest.main()
