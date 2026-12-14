import unittest
from arcloom.contracts import Context, ContextOverflow, Task
from arcloom_context import Budget, ContextItem, ContextPipeline
from arcloom_context.selection import PrefixAllocator, PhaseRanker


class Selection(unittest.TestCase):
    def test_logarithmic_trials(self):
        for count, expected in [(10,4),(100,7),(1000,10)]:
            probes = []
            items = tuple(ContextItem(str(i), "info") for i in range(count))
            def cost(keys):
                probes.append(len(keys))
                return len(keys)
            keys = PrefixAllocator()(items, Budget(count//2, cost))
            self.assertEqual(len(keys), count//2)
            self.assertLessEqual(len(probes), expected)

    def test_explain_does_not_disclose_keys(self):
        view = Context(Task("1","q"), (), (), references={"sensitive": "private", "public": "visible"})
        pipe = ContextPipeline(limit=1024, reserve_output=128, explain=True,
                               filters=[lambda ctx,items:items[1:]])
        report = pipe.prepare(view, model=object(), run_id="1").report
        self.assertNotIn("sensitive", str(report))
        self.assertNotIn("private", str(report))
        self.assertEqual({item["reason"] for item in report["selection"]}, {"filtered","retained"})

    def test_refuse_loss_of_pinned_evidence(self):
        item = ContextItem("proof", "x"*1500+"R-17", "document", compressible=True,
                           removable=False, metadata={"preserve":["R-17"]})
        pipe = ContextPipeline(limit=800, reserve_output=100, providers=[lambda view:[item]])
        with self.assertRaises(ContextOverflow) as caught:
            pipe.prepare(Context(Task("x","test"), (), ()), model=object(), run_id="r")
        self.assertEqual(caught.exception.report["evidence_rejected"], 1)

    def test_explained_costs_close_on_the_final_wire_budget(self):
        items = [ContextItem("one", "short"), ContextItem("two", "x" * 2000)]
        pipe = ContextPipeline(limit=850, reserve_output=100, explain=True, providers=[lambda ctx: items])
        report = pipe.prepare(Context(Task("task", "ask"), (), ()), model=object(), run_id="t").report
        rows = sorted(report["selection"], key=lambda r: r["position"])
        self.assertEqual(rows[-1]["remaining_after"], 750 - report["used"])
        rejected = next(row for row in rows if row["reason"] == "budget")
        self.assertEqual(rejected["remaining_before"], rejected["remaining_after"])
        self.assertGreater(rejected["delta"], rejected["remaining_before"])

    def test_stage_weights(self):
        rank = PhaseRanker({"document":10}, {"document":-10})
        items = [ContextItem("ref", "doc", "document")]
        self.assertEqual(rank(Context(Task("a","x"), (), ()), items)[0].priority, 60)
        self.assertEqual(rank(Context(Task("a","x"), ("seen",), ()), items)[0].priority, 40)
