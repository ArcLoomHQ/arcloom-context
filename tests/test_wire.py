import io
import json
import unittest
from importlib.util import find_spec
from unittest.mock import patch

from arcloom import Profile
from arcloom.contracts import Task, Tool, ToolSpec
from arcloom_context import ContextPipeline


def response(action):
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(action)}}]}).encode())


@unittest.skipUnless(find_spec("arcloom_chat_completions"), "Install test dependencies")
class WireTests(unittest.TestCase):
    def test_actual_post_is_measured_including_tools_and_action_protocol(self):
        from arcloom_chat_completions import ChatModel

        model = ChatModel("https://example.test", "wire")
        actions = [response({"kind": "tool", "name": "read", "arguments": {}}),
                   response({"kind": "reply", "text": "done"})]
        tool = Tool(ToolSpec("read", "load document", ()), "1", lambda args, invocation: {"body": "文" * 50000})
        events = []
        host = Profile("demo", model, (tool,), context_policy=ContextPipeline(
            limit=4096, reserve_output=512,
        )).build(events.append)
        with patch("arcloom_chat_completions.urlopen", side_effect=actions) as sender:
            result = host.run(Task("id", "edit", "keep instruction"))
        self.assertEqual(result.status, "completed")
        reports = [e.details["budget"] for e in events if e.kind == "context_built"]
        self.assertEqual(len(reports), 2)
        for call, report in zip(sender.call_args_list, reports):
            body = call.args[0].data
            self.assertEqual(len(body), report["used"])
            self.assertEqual(report["rendering"], "adapter")
            self.assertLessEqual(len(body), 3584)
            self.assertIn("keep instruction", json.loads(body)["messages"][0]["content"])
            self.assertEqual(json.loads(body)["max_tokens"], 512)
        self.assertGreater(reports[1]["before"], 300000)

    def test_mandatory_overflow_never_sends_http(self):
        from arcloom_chat_completions import ChatModel

        model = ChatModel("https://example.test", "wire")
        host = Profile("demo", model, context_policy=ContextPipeline(limit=200, reserve_output=64)).build()
        with patch("arcloom_chat_completions.urlopen") as sender:
            result = host.run(Task("id", "ok"))
        self.assertEqual((result.status, result.steps), ("context_limit", 0))
        sender.assert_not_called()
