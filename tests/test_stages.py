import unittest
from dataclasses import replace
from types import SimpleNamespace

from arcloom.contracts import Context, Feedback, Message, Task
from arcloom_context import (
    CompactTurns, ContextItem, ContextPipeline, Deduplicate, PermissionFilter, RankByQuery, SessionRecall,
)


class Model:
    name = "test"


class StageTests(unittest.TestCase):
    def test_summary_and_dedup_preserve_pairs_and_original_content(self):
        older = (Message("user", "first"), Message("assistant", "first answer"))
        recent = (Message("user", "latest"), Message("assistant", "last answer"))
        original = Context(Task("id", "ask"), (), (), older + older + recent)
        policy = ContextPipeline(Deduplicate(), CompactTurns(keep=1, max_chars=80), limit=1800, reserve_output=200)
        plan = policy.prepare(original, model=Model(), run_id="r")
        self.assertEqual(plan.context.messages, recent)
        self.assertEqual(plan.context.references["earlier_turns"]["count"], 1)
        self.assertIn("first", plan.context.references["earlier_turns"]["excerpt"])
        self.assertEqual(len(original.messages), 6)
        self.assertEqual(sum(plan.report["breakdown"].values()), plan.report["used"])

    def test_rank_promotes_relevant_older_material_without_reordering_messages(self):
        one = ContextItem("hotel", "订单地址 " + "a" * 160, source="document")
        two = ContextItem("notes", "x" * 160, source="document")
        context = Context(Task("id", "订单地址在哪里"), (), ())
        pipeline = ContextPipeline(
            RankByQuery(), limit=535, reserve_output=100, providers=(lambda view: [one, two],),
        )
        result = pipeline.prepare(context, model=Model(), run_id="one")
        self.assertEqual(result.context.references, {"hotel": one.content})
        self.assertEqual(result.report["dropped"], {"document": 1})

    def test_composable_filter_gets_a_copy(self):
        def hide(context, items):
            context.references["private"].clear()
            return [entry for entry in items if entry.key != "ref:private"]

        context = Context(Task("id", "ask"), (Feedback("keep"),), (), references={"private": ["secret"]})
        plan = ContextPipeline(hide, limit=2000, reserve_output=300).prepare(context, model=Model(), run_id="id")
        self.assertEqual(plan.context.references, {})
        self.assertEqual(context.references["private"], ["secret"])

    def test_bad_processor_cannot_remove_mandatory_reference(self):
        def provider(context):
            return [ContextItem("evidence", "required", removable=False)]

        policy = ContextPipeline(lambda context, items: [], limit=500, reserve_output=20, providers=(provider,))
        with self.assertRaises(ValueError):
            policy.prepare(Context(Task("id", "test"), (), ()), model=Model(), run_id="r")

    def test_recall_searches_only_the_chosen_session_and_excludes_visible_pairs(self):
        class History:
            scope = "one"
            store = SimpleNamespace(path="test", tenant_id="lab", user_id="a")

            def history(self, after, limit):
                return [
                    SimpleNamespace(number=1, request="查 ORD-1001", answer="old evidence", status="completed"),
                    SimpleNamespace(number=2, request="ORD-1001", answer="pending", status="waiting"),
                    SimpleNamespace(number=3, request="ORD-1001", answer="visible", status="completed"),
                ][after:after + limit]

        provider = SessionRecall(History())
        context = Context(Task("ask", "ORD-1001"), (), (), (
            Message("user", "ORD-1001"), Message("assistant", "visible"),
        ))
        hits = provider(context)
        self.assertEqual(list(PermissionFilter("lab", user_id="a")(context, hits)), list(hits))
        self.assertEqual(list(PermissionFilter("lab", user_id="b")(context, hits)), [])
        self.assertEqual([item.key for item in hits], ["recall_1"])
        self.assertEqual(provider(replace(context, task=Task("id", "no match"))), ())
        with self.assertRaises(PermissionError):
            provider.validate_session(SimpleNamespace(scope="other"))

    def test_large_removable_provider_value_supports_an_injected_compressor(self):
        provider = lambda context: [ContextItem("snippet", "long text" * 500, compressible=True)]
        policy = ContextPipeline(
            limit=600, reserve_output=100, providers=(provider,), compressor=lambda data: data[:10],
        )
        view = policy.prepare(Context(Task("one", "hello"), (), ()), model=Model(), run_id="one")
        self.assertEqual(view.context.references["snippet"], "long textl")
        self.assertEqual(view.report["compressed"], 1)

    def test_cannot_split_a_turn_to_squeeze_in_its_answer(self):
        view = Context(Task("one", "hello"), (), (), (
            Message("user", "old fact"), Message("assistant", "ok"),
            Message("user", "x" * 1500), Message("assistant", "yes"),
        ))
        policy = ContextPipeline(limit=600, reserve_output=100)
        output = policy.prepare(view, model=Model(), run_id="one")
        self.assertEqual(output.context.messages, view.messages[:2])
        self.assertEqual(output.report["dropped"], {"turn": 1})
