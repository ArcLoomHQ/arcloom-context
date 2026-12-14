"""Explicit data sources. Credentials and actor identity come from the host."""

from copy import deepcopy
from pathlib import Path

from .items import ContextItem


class Documents:
    """A small corpus for downstream retrieval. Each record is a ContextItem mapping."""

    name = "documents@1"

    def __init__(self, records):
        self.items = tuple(ContextItem(source="document", **deepcopy(record)) for record in records)

    def __call__(self, context):
        return deepcopy(self.items)


class SessionMemory:
    """Use only explicitly selected preferences from the bound session view."""

    name = "memory@1"

    def __init__(self, session, keys):
        self.session = session
        if isinstance(keys, str) or not keys:
            raise ValueError("Specify a nonempty sequence of memory keys")
        self.keys = tuple(keys)

    def validate_session(self, session):
        if session.scope != self.session.scope or session.store.path != self.session.store.path:
            raise PermissionError("Memory belongs to a different session")

    def __call__(self, context):
        _, refs = self.session.context(memory_keys=self.keys)
        memory = refs.get("memory", {})
        for key in self.keys:
            if key in memory:
                yield ContextItem("memory:" + key, memory[key], "memory", priority=75)


class PinnedArtifacts:
    name = "artifacts@1"

    def __init__(self, store, references):
        self.store = store
        self.references = tuple(references)

    def validate_session(self, session):
        if (session.store.tenant_id, session.store.user_id) != (self.store.tenant_id, self.store.actor):
            raise PermissionError("Artifact reader belongs to a different actor")

    def revalidate(self, batch):
        for ref in self.references:
            if self.store.ref(ref.artifact_id, ref.version) != ref:
                return False
        return True

    def __call__(self, context):
        for ref in self.references:
            yield ContextItem(
                f"artifact:{ref.artifact_id}:{ref.version}", self.store.read_text(ref),
                "artifact", compressible=True, metadata={"tenant_id": self.store.tenant_id},
            )


def session_memory(path, tenant_id, user_id, session, keys):
    from arcloom_sessions import SessionStore

    store = SessionStore(Path(path), tenant_id=tenant_id, user_id=user_id)
    return SessionMemory(store.open(session), keys)
