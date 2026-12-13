import unittest
from dataclasses import replace

import arcloom_context as api
from arcloom.contracts import Context, Task
from arcloom_context.items import assemble


class ContractTests(unittest.TestCase):
    def test_all_eleven_public_roles(self):
        for role in ("ContextProvider", "ContextFilter", "ContextRetriever", "ContextRanker",
                     "ContextCompressor", "TokenCounter", "BudgetAllocator", "ContextAssembler",
                     "ContextCache", "ContextOffloader", "ContextInspector"):
            self.assertIn(role, api.__all__)
            self.assertTrue(getattr(api, role)._is_protocol)

    def test_metadata_does_not_become_model_input(self):
        item = api.ContextItem("memo", "body", metadata={"tenant": "internal"})
        view = assemble(Context(Task("id", "test"), (), ()), [replace(item, priority=30)])
        self.assertEqual(view.references, {"memo": "body"})
        with self.assertRaises(TypeError):
            replace(item, metadata=None)

    def test_allocator_measures_subsets_with_reservation_already_removed(self):
        budget = api.Budget(12, lambda keys: 8 + 4 * len(tuple(keys)))
        self.assertEqual(budget.measure(["one"]), budget.available)
        self.assertGreater(budget.measure(["one", "two"]), budget.available)
