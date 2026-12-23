from __future__ import annotations

import unittest

from eval_alarm.settings import DEFAULTS, LONGEST_TIMEOUT, checked

WHOLE = "alarm window and min_baseline must be whole numbers, min_baseline not above window"
REFUSED: list[tuple[object, str]] = [
    ([], "it is not a JSON object"),
    (None, "it is not a JSON object"),
    ({"rnus": 3, "modle": "x"}, "unknown setting modle, rnus"),
    ({"alarm": 5}, "alarm must be an object"),
    ({"alarm": None}, "alarm must be an object"),
    ({"command": ""}, "command must be a non-empty string"),
    ({"command": ["llm"]}, "command must be a non-empty string"),
    ({"model": "  "}, "model must be a non-empty string"),
    ({"prompt": 5}, "prompt must be a non-empty string"),
    ({"runs": 0}, "runs must be a whole number, 1 or more"),
    ({"runs": True}, "runs must be a whole number, 1 or more"),
    ({"runs": 2.0}, "runs must be a whole number, 1 or more"),
    ({"runs": None}, "runs must be a whole number, 1 or more"),
    ({"timeout": "300"}, "timeout must be a whole number of seconds, 2147483 at most"),
    ({"timeout": 0}, "timeout must be a whole number of seconds, 2147483 at most"),
    ({"covers": "skills"}, "covers must be a list of paths"),
    ({"covers": ["skills", ""]}, "covers must be a list of paths"),
    ({"covers": [1]}, "covers must be a list of paths"),
    ({"alarm": {"windw": 5}}, "unknown alarm setting windw"),
    ({"alarm": {"window": 2, "min_baseline": 3}}, WHOLE),
    ({"alarm": {"window": 0}}, WHOLE),
    ({"alarm": {"min_baseline": 1.5}}, WHOLE),
    ({"alarm": {"drop_margin": -0.1}}, "alarm drop_margin must be a number from 0 to 1"),
    ({"alarm": {"slide_margin": 1.1}}, "alarm slide_margin must be a number from 0 to 1"),
    ({"alarm": {"spread_margin": True}}, "alarm spread_margin must be a number from 0 to 1"),
]


class TestChecked(unittest.TestCase):
    def test_what_is_left_out_takes_the_default(self) -> None:
        self.assertEqual(checked({}), DEFAULTS)
        given = checked({"runs": 5, "alarm": {"window": 9}, "description": "for people"})
        self.assertEqual((given["runs"], given["timeout"]), (5, 300))
        self.assertEqual((given["alarm"]["window"], given["alarm"]["min_baseline"]), (9, 3))

    def test_the_defaults_themselves_are_never_changed(self) -> None:
        checked({"alarm": {"window": 9}})
        self.assertEqual(DEFAULTS["alarm"]["window"], 5)

    def test_every_refusal_names_the_setting(self) -> None:
        for given, words in REFUSED:
            with self.subTest(given), self.assertRaises(ValueError) as caught:
                checked(given)
            self.assertEqual(str(caught.exception), words)

    def test_a_timeout_longer_than_a_process_can_be_waited_for(self) -> None:
        self.assertEqual(checked({"timeout": LONGEST_TIMEOUT})["timeout"], LONGEST_TIMEOUT)
        with self.assertRaisesRegex(ValueError, "timeout must be"):
            checked({"timeout": LONGEST_TIMEOUT + 1})


if __name__ == "__main__":
    unittest.main()
