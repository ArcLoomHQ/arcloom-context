from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase, skipUnless
from importlib.util import find_spec

from arcloom import Profile
from arcloom.contracts import Task
from arcloom_context import ContextPipeline, PinnedArtifacts, LocalCache


class Revoke(TestCase):
    @skipUnless(find_spec("arcloom_artifacts"), "Install artifacts")
    def test_revoke_after_assembly_before_dispatch(self):
        from arcloom_artifacts import ArtifactStore
        with TemporaryDirectory() as folder:
            path = Path(folder)/"db"
            owner = ArtifactStore(path,tenant_id="x",actor="owner")
            guest = ArtifactStore(path,tenant_id="x",actor="reader")
            ref = owner.create("file","private" * 700)
            owner.grant("file","reader","read")
            class Model:
                name = "no"
                def decide(self, ctx):
                    raise AssertionError("revoked data sent to model")
            def trace(event):
                if event.kind == "context_built":
                    owner.revoke("file","reader")
            pipe = ContextPipeline(limit=1000,reserve_output=100,cache=LocalCache(),
                                   providers=[PinnedArtifacts(guest,[ref])])
            r = Profile("guard",Model(),context_policy=pipe).build(trace).run(Task("id","q"))
            self.assertEqual((r.status,r.steps),("context_revoked",0))
