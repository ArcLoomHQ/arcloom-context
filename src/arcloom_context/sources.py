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


class VerifiedEvidence:
    """Re-read a pinned, authorized text version and ground literal facts in one bounded passage."""

    def __init__(self, store, reference, *, anchor, required, width=320, derive=None, revision="1"):
        import hashlib
        self.store = store
        self.reference = reference
        self.anchor = anchor
        self.facts = tuple(required)
        if (not isinstance(anchor, str) or not anchor or type(width) is not int or width < len(anchor)
                or not self.facts or not all(isinstance(f,str) and f for f in self.facts)):
            raise ValueError("Provide an anchor, width and nonempty evidence terms")
        self.width = width
        self.derive = derive
        self.name = "verified@1/" + hashlib.sha256(repr((reference, anchor, self.facts, width, revision)).encode()).hexdigest()

    def validate_session(self, session):
        if (session.store.tenant_id, session.store.user_id) != (self.store.tenant_id, self.store.actor):
            raise PermissionError("Invalid evidence scope")

    def _passage(self):
        text = self.store.read_text(self.reference)
        position = text.find(self.anchor)
        if position < 0 or text.find(self.anchor, position + 1) >= 0:
            raise ValueError("Missing or ambiguous evidence anchor")
        excerpt = text[position:position+self.width]
        if not all(term in excerpt for term in self.facts):
            raise ValueError("Required evidence missing from original")
        return position, excerpt

    def __call__(self, context):
        position, excerpt = self._passage()
        # Only allow extractive previews. Even a correct identifier can accompany an invented number.
        preview = self.derive(excerpt) if self.derive else excerpt
        if not isinstance(preview,str) or preview not in excerpt or not all(t in preview for t in self.facts):
            preview = excerpt
        ref = self.reference
        meta = {"tenant_id":self.store.tenant_id,"user_id":self.store.actor,
                "document":ref.artifact_id,"version":ref.version,"sha256":ref.sha256,
                "start":position,"preserve":self.facts}
        return (ContextItem(f"evidence:{ref.artifact_id}:{ref.version}:{position}",
                            preview, "artifact", removable=False, metadata=meta),)

    def revalidate(self, batch):
        position, excerpt = self._passage()
        return all(item.metadata["start"] == position and item.content in excerpt for item in batch)
