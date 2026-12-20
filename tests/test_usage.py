import unittest

from scripts.usage import accumulate


class UsageTest(unittest.TestCase):
    def test_rollover(self):
        state = {}

        def add(value, instance="A", month="2026-12"):
            raw = {
                "stat": [{"name": "user>>>Phone>>>traffic>>>uplink", "value": value}]
            }
            accumulate(state, raw, instance, month)
            return state["months"][month]["Phone"]["uplink"]

        self.assertEqual(add(120), 120)
        self.assertEqual(add(120), 120)
        self.assertEqual(add(150), 150)
        self.assertEqual(add(200, "B"), 350)
        self.assertEqual(add(205, "B", "2027-01"), 5)
        self.assertEqual(add(2, "B", "2027-01"), 7)
