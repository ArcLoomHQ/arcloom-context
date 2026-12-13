import unittest
from types import SimpleNamespace

from arcloom.contracts import Context, Feedback, Task
from arcloom_context import (
    Budget, ContextItem, ContextPipeline, Documents, DynamicAllocator, ExpiryFilter, FixedRatioAllocator,
    MetadataRanker, PermissionFilter, PinnedArtifacts, SensitiveFilter, SessionMemory, TemplateAssembler,
)


class PolicyTests(unittest.TestCase):
    def test_filter_before_retrieval_and_counting(self):
        records = [
            {"key": "one", "content": "visible", "metadata": {"tenant_id": "lab", "roles": ["edit"]}},
            {"key": "two", "content": "secret", "metadata": {"tenant_id": "other"}},
            {"key": "three", "content": "secret", "metadata": {"tenant_id": "lab", "roles": ["admin"]}},
            {"key": "four", "content": "secret", "metadata": {"public": True, "expires_at": 42}},
            {"key": "five", "content": "secret", "metadata": {"public": True, "user_id": "other"}},
            {"key": "six", "content": "secret"},
        ]
        seen = []

        def retrieve(view, items):
            seen.append((view, items))
            return items

        class Renderer:
            def render_request(self, view):
                seen.append(view)
                return str(view)

        policy = ContextPipeline(
            limit=1500, reserve_output=100, providers=[Documents(records)], retriever=retrieve,
            filters=[PermissionFilter("lab", ["edit"], user_id="reader"), ExpiryFilter(lambda: 42),
                     SensitiveFilter(["token="])], assembler=TemplateAssembler("资料 {content}"),
        )
        view = Context(Task("id", "ok"), (), (), references={"raw": {"text": "TOKEN=secret"}})
        plan = policy.prepare(view, model=Renderer(), run_id="id")
        self.assertEqual(plan.context.references, {"one": "资料 visible"})
        self.assertNotIn("secret", repr(seen))
        self.assertNotIn("visible", str(plan.report))
        with self.assertRaises(PermissionError):
            policy.validate_session(SimpleNamespace(store=SimpleNamespace(tenant_id="lab", user_id="other")))

    def test_reject_protected_or_fixed_sensitive_text(self):
        policy = ContextPipeline(limit=900, reserve_output=10, filters=(SensitiveFilter(["secret"]),))
        for context in (Context(Task("id", "secret"), (), ()),
                        Context(Task("id", "hey"), (Feedback("secret"),), ())):
            with self.assertRaises(PermissionError):
                policy.prepare(context, model=object(), run_id="id")

    def test_strict_ratio_reserves_mandatory_and_dynamic_borrows(self):
        items = (ContextItem("required", "r", removable=False), ContextItem("doc", "info", "document"))
        budget = Budget(35, lambda keys: 10 + len(keys) * 10)
        fixed = FixedRatioAllocator({"document": 0.5})
        self.assertEqual(fixed(items, budget), {"required"})
        self.assertEqual(DynamicAllocator()(items, budget), {"required", "doc"})
        with self.assertRaises(ValueError):
            FixedRatioAllocator({"document": 0.9, "turn": 0.2})

    def test_sort_by_time_or_importance_without_reordering(self):
        items = [ContextItem("a", "old", metadata={"timestamp": 1, "importance": 10}),
                 ContextItem("b", "new", metadata={"timestamp": 2, "importance": 1})]
        for field, best in (("importance", "a"), ("timestamp", "b")):
            ranked = list(MetadataRanker(field)(None, items))
            self.assertEqual([item.key for item in ranked], ["a", "b"])
            self.assertEqual(max(ranked, key=lambda item: item.priority).key, best)

    def test_memory_and_pinned_provider_check_scope(self):
        session = SimpleNamespace(scope="tenant", store=SimpleNamespace(path="db"),
                                  context=lambda memory_keys: ((), {"memory": {"style": "brief", "other": "x"}}))
        provider = SessionMemory(session, ["style"])
        self.assertEqual([item.content for item in provider(None)], ["brief"])
        with self.assertRaises(PermissionError):
            provider.validate_session(SimpleNamespace(scope="other"))
        store = SimpleNamespace(tenant_id="org", actor="a", read_text=lambda ref: str(ref.version))
        source = PinnedArtifacts(store, [SimpleNamespace(artifact_id="doc", version=3)])
        self.assertEqual(next(source(None)).content, "3")
        with self.assertRaises(PermissionError):
            source.validate_session(SimpleNamespace(store=SimpleNamespace(tenant_id="org", user_id="b")))
