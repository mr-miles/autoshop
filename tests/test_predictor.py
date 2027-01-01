import sys
import unittest
from datetime import date

sys.path.insert(0, "addon")
from autoshop import predictor as p


class Raisins(unittest.TestCase):  # PRED-1
    data = [
        (date(2024, 12, 16), 12.5),
        (date(2025, 3, 13), 15),
        (date(2025, 8, 13), 17.5),
        (date(2026, 5, 4), 5),
        (date(2026, 12, 6), 10),
    ]

    def test_frequency_and_due_date(self):
        f = p.calculate(self.data, date(2026, 12, 31))
        self.assertAlmostEqual(f.days_per_unit, 15.08, places=1)
        self.assertEqual(p.next_due(date(2026, 12, 6), 10, f.days_per_unit), date(2027, 5, 6))
        self.assertEqual(f.confidence, "medium")
        self.assertAlmostEqual(f.spread, 0.54, places=2)

    def test_same_day_combined(self):
        d = self.data + [(date(2026, 12, 6), 0)]
        self.assertEqual(p.calculate(d, date(2026, 12, 31)).gaps, 4)

    def test_single_purchase_has_no_frequency(self):
        self.assertIsNone(p.calculate(self.data[:1], date(2026, 12, 31)))


if __name__ == "__main__":
    unittest.main()
