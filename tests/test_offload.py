import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

from arcloom import Profile
from arcloom.contracts import Context, ContextOverflow, Decision, Observation, Reply, Task, Tool, ToolCall, ToolSpec
from arcloom_context import ContextPipeline


@unittest.skipUnless(find_spec("arcloom_artifacts"), "Install the artifacts extra")
class OffloadTests(unittest.TestCase):
    def setUp(self):
        from arcloom_artifacts import ArtifactStore
        from arcloom_context.offload import ArtifactOffloader

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = ArtifactStore(Path(directory.name) / "data.sqlite", tenant_id="team", actor="user")
        self.offloader = ArtifactOffloader(self.store, page_chars=80)
        self.tool = Tool(ToolSpec("read", "test", ()), "1", lambda args, invocation: {"text": "a" * 50000})

    def test_region_expiry_and_wrong_actor(self):
        from arcloom_context.offload import ArtifactOffloader

        record = {"sections": {"摘要": "先验证再提交"}, "evidence": {"R": "proof"}}
        ref = self.offloader.reference(record)
        self.offloader.persist(record, ref, "run")
        self.assertEqual(self.offloader.region(ref, section="摘要", offset=1, size=2),
                         {"excerpt": "验证", "next_offset": 3})
        self.assertEqual(self.offloader.region(ref, evidence="R")["excerpt"], "proof")
        with self.assertRaises(LookupError):
            self.offloader.region(ref, evidence="missing")
        expired = ArtifactOffloader(self.store, expires_at=lambda ref: 1, clock=lambda: 2)
        with self.assertRaises(TimeoutError):
            expired.region(ref)
        with self.assertRaises(PermissionError):
            expired.region(dict(ref, artifact_id="another-actor"))

    def test_files_backend_reopens_and_verifies_reference(self):
        from arcloom_context.offload import artifact_offloader

        with tempfile.TemporaryDirectory() as folder:
            options = dict(path=Path(folder) / "files.sqlite", tenant_id="team",
                           actor="user", directory=Path(folder) / "blobs")
            offloader = artifact_offloader(**options)
            data = {"body": "abc" * 5000}
            ref = offloader.reference(data)
            offloader.persist(data, ref, "run")
            self.assertEqual(artifact_offloader(**options).read(ref), data)
            self.assertTrue(any(path.is_file() for path in options["directory"].rglob("*")))

    def test_roundtrip_with_paging_and_duplicate_offloads(self):
        class Inspect:
            name = "inspect"

            def decide(self, context):
                if not context.history:
                    return Decision(ToolCall("read", {}))
                if len(context.history) == 1:
                    ref = context.history[0].result["_arcloom"]["artifact"]
                    return Decision(ToolCall("read_context_page", {"artifact_id": ref["artifact_id"], "offset": 300}))
                return Decision(Reply(context.history[-1].result["excerpt"]))

        policy = ContextPipeline(limit=3000, reserve_output=300, offloader=self.offloader)
        profile = Profile("test", Inspect(), (self.tool,), plugins=(self.offloader.reader(),), context_policy=policy)
        for index in range(2):
            result = profile.build().run(Task(str(index), "read"))
            self.assertEqual(result.answer, "a" * 80)
            self.assertEqual(result.tool_calls, 2)
            data = result.state.history[0].result
            self.assertEqual(len(data["text"]), 50000)
            reference = self.offloader.reference(data)
            self.assertEqual(self.offloader.read(reference), data)
            self.assertEqual(len(self.store.history(reference["artifact_id"])), 1)

    def test_rejection_creates_no_artifact(self):
        content = {"text": "secret" * 1000}
        view = Context(Task("a", "must keep" * 500), (Observation("read", content),), ())
        policy = ContextPipeline(limit=500, reserve_output=100, offloader=self.offloader)
        with self.assertRaises(ContextOverflow):
            policy.prepare(view, model=SimpleNamespace(name="mock"), run_id="one")
        with self.assertRaises(KeyError):
            self.store.head(self.offloader.reference(content)["artifact_id"])

    def test_reader_rejects_unrelated_artifact_ids(self):
        self.store.create("secret", "other content")

        class ReadOther:
            name = "read-other"

            def step(self, session, stage):
                entry = session.call_tool(ToolCall("read_context_page", {"artifact_id": "secret", "offset": 0}))
                return Reply(entry.failure.code)

        host = Profile("test", strategy=ReadOther(), plugins=(self.offloader.reader(),)).build()
        self.assertEqual(host.run(Task("one", "read other")).answer, "artifact_unavailable")
        with self.assertRaises(PermissionError):
            self.offloader.validate_session(SimpleNamespace(store=SimpleNamespace(tenant_id="team", user_id="other")))
