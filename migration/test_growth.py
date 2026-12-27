"""Tests of the growth measurement. They need no program."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "cli"))
import growth  # noqa: E402


class Growth(unittest.TestCase):
    def test_the_summary_takes_the_middle_of_odd_and_even_counts(self) -> None:
        self.assertEqual(growth.summary([9, 1, 2]), {"median": 2, "min": 1, "max": 9})
        self.assertEqual(growth.summary([4, 1, 2, 9]), {"median": 3, "min": 1, "max": 9})

    def test_both_sizes_take_turns_and_the_first_run_is_not_counted(self) -> None:
        sizes: list[int] = []

        def sample(n: int) -> dict[str, float]:
            sizes.append(n)
            return {"a": 1000 if len(sizes) == 1 else n}

        found = growth.measure(sample, 5, 2)["milliseconds"]["a"]
        self.assertEqual(sizes, [5, 5, 10, 5, 10])
        self.assertEqual(found, {"5": {"median": 5, "min": 5, "max": 5}, "10": {"median": 10, "min": 10, "max": 10}, "growth": 2})

    def test_a_wrong_result_or_size_stops_the_measurement(self) -> None:
        def wrong(_: int) -> dict[str, float]:
            raise growth.Wrong("wrong result")

        self.assertRaises(growth.Wrong, growth.measure, wrong, 1, 1)
        for size, runs in ((0, 1), (1, 0), (-1, 1)):
            self.assertRaises(ValueError, growth.measure, lambda _: {"a": 1.0}, size, runs)


if __name__ == "__main__":
    unittest.main()
