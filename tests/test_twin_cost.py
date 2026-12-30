"""lab/twin_cost.py: the pair's cost sentence (loop#767)."""
import importlib.util
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("twin_cost", Path(__file__).resolve().parent.parent / "lab/twin_cost.py")
twin_cost = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(twin_cost)


class TwinCostTest(unittest.TestCase):
    def said(self, before, after, balance='{"spendable_msat": 440298}'):
        return twin_cost.line("lab-3", f'{{"spent_today_msat": {before}}}', after, balance)

    def test_cost_and_days(self):
        self.assertEqual(self.said(1000, '{"spent_today_msat": 2000}'),
                         "the pair cost lab-3's wallet 1000 msat; at one pair a day its wallet covers more than 30 days of them")
        self.assertEqual(self.said(0, '{"spent_today_msat": 1000}', '{"spendable_msat": 7500}'),
                         "the pair cost lab-3's wallet 1000 msat; at one pair a day its wallet covers 7 days of them")
        self.assertEqual(self.said(1000, '{"spent_today_msat": 1000}'), "the pair cost lab-3's wallet nothing")

    def test_nothing_is_said_when_it_cannot_be_told(self):
        self.assertIsNone(self.said(2000, '{"spent_today_msat": 0}'))  # a new UTC day
        self.assertIsNone(self.said(0, ''))
        self.assertIsNone(self.said(0, '{"spent_today_msat": 1000}', '{"error": "no wallet"}'))


if __name__ == "__main__":
    unittest.main()
