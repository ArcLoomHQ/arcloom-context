import io
import json
import unittest
from importlib.util import find_spec
from unittest.mock import patch

from arcloom.contracts import Context, Decision, ModelFailure, Observation, Reply, Task, ToolCall
from arcloom_context import (
    ContextPipeline, Excerpt, ModelCompressor, PrefixCache, Utf8Bytes,
)


class CompressionTests(unittest.TestCase):
    def prepare(self, compressor):
        view = Context(Task("ask", "edit"), (
            Observation("one", {"body": "a" * 9000}),
            Observation("two", {"body": "b" * 9000}),
        ), ())
        policy = ContextPipeline(limit=1200, reserve_output=100, compressor=compressor)
        return policy.prepare(view, model=object(), run_id="one")

    def test_model_budget_and_usage_reset_for_each_request(self):
        calls = []

        class Summary:
            def decide(self, context):
                calls.append(context)
                return Decision(Reply("short"), 50, 8)

        compressor = ModelCompressor(Summary(), max_chars=128, max_output_tokens=16)
        for _ in range(2):
            plan = self.prepare(compressor)
            self.assertEqual(plan.context.history[0].result["summary"], "short")
            self.assertEqual(plan.report["summary_model"], {
                "calls": 1, "input_tokens": 50, "output_tokens": 8,
                "fallbacks": 1, "missing_usage": 0, "input_clipped": 1,
            })
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(not view.tools and len(view.task.request) == 128
                            and view.max_output_tokens == 16 for view in calls))

    def test_failed_or_nonreply_model_uses_rule_without_executing_tools(self):
        class Broken:
            def decide(self, context):
                raise ModelFailure("unavailable")

        class Invalid:
            def decide(self, context):
                return Decision(ToolCall("write", {}))

        for model in (Broken(), Invalid()):
            plan = self.prepare(ModelCompressor(model, fallback=Excerpt(8)))
            self.assertEqual(plan.report["summary_model"]["fallbacks"], 2)
            self.assertEqual(plan.report["summary_model"]["missing_usage"], 1)
            self.assertEqual(plan.context.history[-1].result["body"], "b" * 8 + "…")

    @unittest.skipUnless(find_spec("arcloom_chat_completions"), "Install the model extra")
    def test_chat_summary_serializes_real_adapter_request_with_fake_transport(self):
        from arcloom_context.compression import chat_summary

        reply = json.dumps({"kind": "reply", "status": "completed", "text": "note"})
        body = {"choices": [{"message": {"content": reply}}]}
        with patch.dict("os.environ", {"ARCLOOM_SUMMARY_API_BASE": "https://test.invalid/v1"}), patch(
            "arcloom_chat_completions.urlopen", return_value=io.BytesIO(json.dumps(body).encode())
        ) as send:
            plan = self.prepare(chat_summary("fixture", max_output_tokens=80))
        request = json.loads(send.call_args.args[0].data)
        self.assertEqual(request["max_tokens"], 80)
        self.assertEqual(json.loads(request["messages"][-1]["content"])["tools"], [])
        self.assertEqual(plan.context.history[0].result["summary"], "note")
        self.assertEqual(plan.report["summary_model"]["missing_usage"], 1)

    def test_shared_prefix_changing_suffix_and_nonadditive_counter(self):
        cache = PrefixCache(capacity=4, block_chars=2)
        self.assertFalse(cache.measure("你好ab旧", Utf8Bytes()).hit)
        result = cache.measure("你好ab新", Utf8Bytes())
        self.assertEqual((result.prefix_chars, result.units), (4, 11))
        self.assertNotIn("你好", repr(cache._values))

        class Merges:
            name = "bpe"

            def __call__(self, request):
                return len(request.replace("abc", "x"))

        result = cache.measure("abcdef", Merges())
        self.assertEqual((result.units, result.prefix_chars), (4, 0))
        self.assertTrue(cache.measure("abcdef", Merges()).hit)
        cache.close()
        self.assertFalse(cache._values)
