import unittest
from dataclasses import replace

from arcloom import Profile
from arcloom.contracts import (
    Context, ContextOverflow, Decision, Feedback, Message, Observation, Reply, Task, Tool, ToolCall, ToolSpec,
)
from arcloom.services import Extension
from arcloom_context import CachedCounter, ContextItem, ContextPipeline, Utf8Bytes, render_context


class Inspect:
    name = "inspect"

    def __init__(self):
        self.seen = []

    def decide(self, context):
        self.seen.append(context)
        if not context.history:
            return Decision(ToolCall("lookup", {}))
        return Decision(Reply("done"))


class PipelineTests(unittest.TestCase):
    def test_large_result_is_compacted_only_in_model_view(self):
        model = Inspect()
        spec = ToolSpec("lookup", "test", ())
        original = {"body": "文" * 50000, "id": "chapter-3"}
        tool = Tool(spec, "1", lambda args, invocation: original)
        events = []
        policy = ContextPipeline(limit=4096, reserve_output=512)
        result = Profile("example", model, (tool,), context_policy=policy).build(events.append).run(Task("id", "edit"))
        self.assertEqual((result.status, result.steps, result.tool_calls), ("completed", 2, 1))
        self.assertEqual(result.state.history[0].result, original)
        self.assertEqual(len(original["body"]), 50000)
        preview = model.seen[-1].history[0].result
        self.assertEqual(preview["id"], "chapter-3")
        self.assertTrue(preview["_arcloom"]["truncated"])
        reports = [e.details["budget"] for e in events if e.kind == "context_built"]
        self.assertEqual(reports[-1]["compressed"], 1)
        for view, report in zip(model.seen, reports):
            self.assertEqual(report["used"], len(render_context(view).encode()))
            self.assertLessEqual(report["used"] + report["reserve_output"], 4096)
        self.assertNotIn("chapter-3", str(events))

    def test_mandatory_data_is_rejected_instead_of_cut(self):
        policy = ContextPipeline(limit=600, reserve_output=100)
        for fields in (
            {"task": Task("id", "x" * 1000)}, {"task": Task("id", "", "x" * 1000)},
            {"tools": (ToolSpec("a", "x" * 1000, ()),)},
            {"references": {"session": {"continuation": {"text": "x" * 1000}}}},
            {"history": (Feedback("x" * 1000),)},
        ):
            context = replace(Context(Task("id", "ok"), (), ()), **fields)
            with self.assertRaises(ContextOverflow):
                policy.prepare(context, model=Inspect(), run_id="one")

    def test_late_injection_and_role_pairs_fit_together(self):
        messages = (Message("user", "past" * 500), Message("assistant", "answer"),
                    Message("user", "recent"), Message("assistant", "answer"))

        def enrich(context):
            return replace(context, references={"extra": "x" * 1000}, messages=messages, history=(Feedback("keep"),))

        model = Inspect()
        profile = Profile("test", model, context_policy=ContextPipeline(limit=650, reserve_output=100),
                          extensions=(Extension("inject", before_model=enrich),))
        result = profile.build().run(Task("id", "ok"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(model.seen[0].messages, messages[-2:])
        self.assertEqual(model.seen[0].references, {})
        self.assertEqual(model.seen[0].history, (Feedback("keep"),))

    def test_exact_boundary_counts_output_and_preserves_smaller_cap(self):
        view = Context(Task("id", "ok"), (), (), max_output_tokens=8)
        used = Utf8Bytes()(render_context(view))
        for delta in (0, -1):
            policy = ContextPipeline(limit=used + 20 + delta, reserve_output=20)
            if delta < 0:
                with self.assertRaises(ContextOverflow):
                    policy.prepare(view, model=Inspect(), run_id="id")
            else:
                self.assertEqual(policy.prepare(view, model=Inspect(), run_id="id").context, view)

    def test_bad_counts_limits_and_duplicate_keys_fail_explicitly(self):
        for limit, output in [(0, 1), (1, 1), (20, -10), (10, True)]:
            with self.assertRaises(ValueError):
                ContextPipeline(limit=limit, reserve_output=output)
        provider = lambda context: [ContextItem("same", 1), ContextItem("same", 2)]
        with self.assertRaises(ValueError):
            ContextPipeline(limit=100, reserve_output=1, providers=(provider,)).prepare(
                Context(Task("id", "ok"), (), ()), model=Inspect(), run_id="one",
            )

    def test_filter_cannot_delete_latest_observation(self):
        policy = ContextPipeline(lambda context, items: (), limit=600, reserve_output=20)
        view = Context(Task("id", "ok"), (Observation("a", {"ok": True}),), ())
        with self.assertRaisesRegex(ValueError, "protected"):
            policy.prepare(view, model=Inspect(), run_id="one")

    def test_cost_cache_evicts_without_keeping_raw_text(self):
        class Counting:
            name = "counting"
            calls = 0

            def __call__(self, value):
                self.calls += 1
                return len(value)

        raw = Counting()
        cached = CachedCounter(raw, capacity=1)
        for text in ("secret", "secret", "second", "secret"):
            self.assertEqual(cached(text), len(text))
        self.assertEqual(raw.calls, 3)
        self.assertNotIn("secret", repr(cached._values))
