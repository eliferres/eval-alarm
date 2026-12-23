from __future__ import annotations

import unittest

from eval_alarm.strictjson import is_integer, is_number, is_share, parse, same

NAN = float("nan")


class TestParse(unittest.TestCase):
    def test_a_value_is_read(self) -> None:
        self.assertEqual(parse('{"a": [1, 2.5, null, true]}'), {"a": [1, 2.5, None, True]})

    def test_what_python_reads_and_the_standard_does_not_allow(self) -> None:
        for text in ("NaN", "Infinity", "-Infinity", '{"mean": NaN}'):
            with self.subTest(text), self.assertRaisesRegex(ValueError, "is not a JSON value"):
                parse(text)

    def test_a_byte_order_mark_is_named_as_the_reason(self) -> None:
        with self.assertRaisesRegex(ValueError, "byte order mark"):
            parse('\ufeff{"a": 1}')

    def test_nesting_too_deep_to_read_is_no_crash(self) -> None:
        for text in ("[" * 200_000, '{"a":' * 200_000):
            with self.subTest(text[:5]), self.assertRaisesRegex(ValueError, "nested too deeply"):
                parse(text)


class TestKinds(unittest.TestCase):
    def test_true_and_false_are_no_numbers(self) -> None:
        for value in (True, False):
            with self.subTest(value):
                self.assertFalse(is_integer(value) or is_number(value) or is_share(value))

    def test_a_share_is_a_number_from_0_to_1(self) -> None:
        for value, wanted in ((0, True), (1, True), (0.25, True), (1.01, False), (-0.1, False)):
            with self.subTest(value):
                self.assertIs(is_share(value), wanted)
        for other in (NAN, float("inf"), "0.5", None, [0.5]):
            with self.subTest(other):
                self.assertFalse(is_share(other))


class TestSame(unittest.TestCase):
    def test_equal_values(self) -> None:
        pairs = [
            (1, 1.0),
            ("a", "a"),
            (None, None),
            (True, True),
            ({"b": 1, "a": [2]}, {"a": [2], "b": 1}),
        ]
        for got, want in pairs:
            with self.subTest(got=got, want=want):
                self.assertTrue(same(got, want))

    def test_different_values(self) -> None:
        pairs = [
            (True, 1),
            (0, False),
            (True, False),
            ("1", 1),
            ([True], [1]),
            ([1, 2], [2, 1]),
            ([1], [1, 1]),
            ({"a": True}, {"a": 1}),
            ({"a": 1}, {"a": 1, "b": 2}),
            ({"a": 1}, [1]),
            (None, 0),
        ]
        for got, want in pairs:
            with self.subTest(got=got, want=want):
                self.assertFalse(same(got, want))


if __name__ == "__main__":
    unittest.main()
