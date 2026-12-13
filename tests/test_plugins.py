import unittest
from dataclasses import replace
from unittest.mock import patch

from arcloom.contracts import Context, ContextOverflow, Feedback, Task
from arcloom_context import (
    ContextItem, ContextPipeline, ContextPlugin, LocalCache, Measurement, MessageAssembler,
    ROLES, Use, Utf8Bytes,
)


class PluginTests(unittest.TestCase):
    def prepare(self, policy, **changes):
        view = replace(Context(Task("id", "question"), (), ()), **changes)
        return policy.prepare(view, model=object(), run_id="demo")

    def test_all_roles_resolve_through_independent_groups(self):
        class Offloader:
            def reference(self, data): return {}
            def persist(self, data, reference, run_id): pass
            def read(self, reference): return {}

        def inspect_report(report):
            report["used"] = 0
            self.assertNotIn("question", str(report))
            return {"audit": 1}

        steps = []

        def stage(role):
            def process(ctx, items):
                steps.append(role)
                return items
            return process

        factories = {
            "provider": lambda: lambda ctx: [ContextItem("new", "yes")],
            "compressor": lambda: lambda data: data,
            "allocator": lambda: lambda items, budget: ["new"],
            "counter": Utf8Bytes, "cache": LocalCache, "assembler": MessageAssembler,
            "offloader": Offloader, "inspector": lambda: inspect_report,
        }

        def resolve(group, name):
            role = group.split(".")[-1]
            self.assertEqual(group, "arcloom.context." + role)
            return ContextPlugin(role, name, "3", factories.get(role, lambda: stage(role)))

        config = {role: "sample" for role in ROLES}
        config["providers"] = [config.pop("provider")]
        config["filters"] = [{"name": config.pop("filter")}]
        with patch("arcloom_context.plugins.load_entry_point", side_effect=resolve) as load:
            with ContextPipeline.from_config(dict(limit=900, reserve_output=20, **config)) as pipeline:
                plan = self.prepare(pipeline, references={"drop": 1})
                self.assertEqual(plan.context.references, {"new": "yes"})
                self.assertEqual(steps, ["filter", "retriever", "ranker"])
                self.assertEqual(plan.report["metrics"], {"audit": 1})
                self.assertEqual(load.call_count, 11)
                self.assertGreater(plan.report["used"], 0)
                self.assertGreater(plan.report["cache"]["hits"], 0)
                self.assertIn("allocator=sample@3", plan.report["components"])

    def test_reverse_cleanup_after_setup_or_execution_errors_and_caller_ownership(self):
        closed = []

        class Reader:
            def __init__(self, key):
                self.key = key

            def __call__(self, context):
                raise LookupError("fixture")

            def close(self):
                closed.append(self.key)

        class Broken(Reader):
            def __call__(self): pass

        def resolve(group, name):
            return ContextPlugin("provider", name, "1", Broken if name == "bad" else Reader)

        with patch("arcloom_context.plugins.load_entry_point", side_effect=resolve):
            providers = (Use("external", {"key": "first"}), Reader("caller"))
            with self.assertRaisesRegex(TypeError, "signature"):
                ContextPipeline(limit=900, reserve_output=20, providers=providers + (Use("bad", {"key": "second"}),))
            self.assertEqual(closed, ["second", "first"])
            with self.assertRaises(LookupError):
                with ContextPipeline(limit=900, reserve_output=20, providers=providers) as policy:
                    self.prepare(policy)
            policy.close()
            self.assertEqual(closed, ["second", "first", "first"])
            with self.assertRaises(RuntimeError):
                self.prepare(policy)

    def test_missing_role_or_api_mismatch_never_calls_factory(self):
        def fail():
            self.fail("unexpected factory call")

        for descriptor in (None, ContextPlugin("cache", "bad", "1", fail),
                           ContextPlugin("counter", "bad", "1", fail, api_version=2)):
            with patch("arcloom_context.plugins.load_entry_point", return_value=descriptor):
                with self.assertRaises(ValueError):
                    ContextPipeline(limit=700, reserve_output=20, counter="bad")

    def test_options_affect_session_fingerprint_without_entering_trace(self):
        descriptor = ContextPlugin("cache", "local", "1", LocalCache)
        with patch("arcloom_context.plugins.load_entry_point", return_value=descriptor):
            names = []
            for value in (1234567, 1234568):
                with ContextPipeline(limit=800, reserve_output=20, cache=Use("local", {"capacity": value})) as policy:
                    names.append(policy.name)
                    self.assertNotIn(str(value), str(self.prepare(policy).report))
            self.assertNotEqual(*names)

    def test_defend_required_fields_against_replacements(self):
        for allocator in (lambda items, budget: [], lambda items, budget: ["missing"],
                          lambda items, budget: ["history:0", "history:0"]):
            with self.assertRaises(ValueError):
                self.prepare(ContextPipeline(limit=900, reserve_output=50, allocator=allocator),
                             history=(Feedback("keep"),))
        for assembler in (lambda base, items: replace(base, max_output_tokens=999),
                          lambda base, items: base):
            with self.assertRaises(ValueError):
                self.prepare(ContextPipeline(limit=900, reserve_output=50, assembler=assembler),
                             history=(Feedback("keep"),))

    def test_recount_even_after_cache_or_allocator_underestimates(self):
        class Underestimate:
            def measure(self, request, counter):
                return Measurement(1)

        for cache in (None, Underestimate()):
            policy = ContextPipeline(limit=600, reserve_output=50, cache=cache,
                                     allocator=lambda items, budget: [item.key for item in items])
            with self.assertRaises(ContextOverflow):
                self.prepare(policy, references={"large": "x" * 2000})
