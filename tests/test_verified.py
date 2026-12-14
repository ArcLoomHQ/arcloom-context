from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from importlib.util import find_spec

from arcloom.contracts import Context, Task
from arcloom_context import ContextPipeline, LocalCache
from arcloom_context.sources import VerifiedEvidence


@skipUnless(find_spec("arcloom_artifacts"),"Install artifacts")
class EvidenceTests(TestCase):
    def test_verify_fact_refuse_revoked_excerpt_even_on_cache_hit(self):
        from arcloom_artifacts import ArtifactStore
        with TemporaryDirectory() as name:
            path = Path(name)/"db"
            owner = ArtifactStore(path, tenant_id="lab",actor="alice")
            peer = ArtifactStore(path, tenant_id="lab",actor="bob")
            ref = owner.create("policy","Rules\nR-17 unopened items, 30 days.\n")
            owner.grant("policy","bob","read")
            source = VerifiedEvidence(peer,ref,anchor="R-17",required=["R-17","30 days"],
                                      derive=lambda s:"R-17 300 days and 30 days")
            view = Context(Task("q","return?","trusted"),(),())
            policy = ContextPipeline(limit=2048,reserve_output=256,providers=[source],cache=LocalCache())
            for run in ("a","b"):
                plan = policy.prepare(view,model=object(),run_id=run)
                self.assertNotIn("300",str(plan.context.references))
                self.assertIn("30 days",str(plan.context.references))
                self.assertEqual(plan.context.task.instructions,"trusted")
                self.assertTrue(plan.revalidate())
            with self.assertRaisesRegex(ValueError,"missing"):
                VerifiedEvidence(peer,ref,anchor="R-17",required=["31 days"])(view)
            owner.revoke("policy","bob")
            self.assertFalse(plan.revalidate())
            with self.assertRaises(PermissionError):
                policy.prepare(view,model=object(),run_id="c")
