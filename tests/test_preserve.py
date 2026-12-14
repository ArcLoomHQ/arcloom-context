from unittest import TestCase

from arcloom.contracts import Context, ContextOverflow, Task
from arcloom_context import ContextItem, ContextPipeline


class Offload:
    def reference(self, value):
        return {"doc":"file"}

    def persist(self, value, ref, run_id):
        raise AssertionError("rejected data must not be persisted")

    def read(self, reference):
        raise AssertionError()


class Preserve(TestCase):
    def test_mandatory_literal_survives_offload_fallback(self):
        item = ContextItem("x", "R-17" + "x"*4096, "document", removable=False,
                           compressible=True, metadata={"preserve":["R-17"]})
        policy = ContextPipeline(limit=900, reserve_output=100, providers=[lambda ctx:[item]],
                                 compressor=lambda text: text[:1500], offloader=Offload())
        with self.assertRaises(ContextOverflow):
            policy.prepare(Context(Task("q","check"), (), ()),model=object(),run_id="one")
