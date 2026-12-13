"""Compare the same two HTTP request bodies without calling a remote model."""

import argparse
import io
import json
from pathlib import Path
from unittest.mock import patch

from arcloom import Profile
from arcloom.contracts import Task, Tool, ToolSpec
from arcloom_artifacts import ArtifactStore
from arcloom_chat_completions import ChatModel
from arcloom_context import ContextPipeline, TiktokenCounter, Utf8Bytes
from arcloom_context.offload import ArtifactOffloader


def reply(action):
    content = {"choices": [{"message": {"content": json.dumps(action)}}]}
    return io.BytesIO(json.dumps(content).encode("utf-8"))


def run(policy):
    model = ChatModel("https://example.test", "mock")
    tool = Tool(ToolSpec("read", "read", ()), "v1", lambda args, invocation: {"body": "文" * 50000})
    responses = [
        reply({"kind": "tool", "name": "read", "arguments": {}}),
        reply({"kind": "reply", "text": "ok"}),
    ]
    events = []
    with patch("arcloom_chat_completions.urlopen", side_effect=responses) as sender:
        host = Profile("demo", model, (tool,), context_policy=policy).build(events.append)
        result = host.run(Task("one", "润色第三段"))
        assert result.status == "completed"
        body = sender.call_args_list[-1].args[0].data
    return body, result, events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoding", help="Optional tiktoken encoding")
    args = parser.parse_args()
    counter = TiktokenCounter(args.encoding) if args.encoding else Utf8Bytes()
    store = ArtifactStore(Path("results/context.sqlite"), tenant_id="test", actor="writer")
    offloader = ArtifactOffloader(store)
    policy = ContextPipeline(limit=4096, reserve_output=512, counter=counter, offloader=offloader)

    raw, _, _ = run(None)
    body, result, events = run(policy)
    reports = [event.details["budget"] for event in events if event.kind == "context_built"]
    report = reports[-1]
    payload = json.loads(json.loads(body)["messages"][-1]["content"])
    preview = payload["history"][0]["result"]
    original = offloader.read(preview["_arcloom"]["artifact"])
    assert original == result.state.history[0].result
    assert len(original["body"]) == 50000
    assert counter(body.decode("utf-8")) == report["used"] <= 4096 - 512
    print("bytes", len(raw), "->", len(body))
    print("input", counter.name, counter(raw.decode("utf-8")), "->", report["used"])
    print("output reservation", report["reserve_output"])
    print("characters restored", len(original["body"]))


if __name__ == "__main__":
    main()
