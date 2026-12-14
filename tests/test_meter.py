import unittest

from arcloom.control import RunControl, activate
from arcloom.contracts import Decision, Reply
from arcloom.quota import Ledger, Limit, Rate
from arcloom_context.compression import ModelCompressor


class MeterTests(unittest.TestCase):
    def test_summary_has_its_own_rate(self):
        class Summary:
            name = "small"

            def decide(self, context):
                return Decision(Reply("short"), 4, 1)

        cap = Limit(20, 100, 2)
        account = Ledger(tenant=cap, user=cap, run=cap, rates={
            ("summary", "small"): Rate(15, 2)}).account("t", "u", "r")
        with activate(RunControl(account=account)):
            result = ModelCompressor(Summary())({"value": "x" * 200})
        self.assertEqual(result["summary"], "short")
        self.assertEqual(account.report()["services"]["summary", "small"]["cost"], 10)
