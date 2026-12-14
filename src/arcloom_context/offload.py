"""Content-addressed offloading and bounded reads through a scoped ArtifactStore."""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from arcloom import Plugin
from arcloom.contracts import Argument, Tool, ToolFailure, ToolSpec
from arcloom_artifacts import ArtifactRef, ArtifactStore, FileBackend


def _encode(result):
    return json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


class ArtifactOffloader:
    """Store exact JSON results in the application-selected tenant and actor scope."""

    name = "artifact-offloader@1"

    def __init__(self, store, *, page_chars: int = 240, expires_at=None, clock=time.time):
        if type(page_chars) is not int or page_chars < 1:
            raise ValueError("page_chars must be positive")
        self.store = store
        self.expires_at, self.clock = expires_at, clock
        self.page_chars = page_chars
        scope = _encode([store.tenant_id, store.actor])
        self.prefix = "ctx-" + sha256(scope.encode()).hexdigest() + "-"

    def validate_session(self, session):
        if (session.store.tenant_id, session.store.user_id) != (self.store.tenant_id, self.store.actor):
            raise PermissionError("Offloader belongs to a different actor")

    def reference(self, result):
        digest = sha256(_encode(result).encode("utf-8")).hexdigest()
        return asdict(ArtifactRef(self.store.tenant_id, self.prefix + digest, 1, digest))

    def persist(self, result, reference, run_id):
        doc = reference["artifact_id"]
        saved = self.store.create(doc, _encode(result), media_type="application/json",
                                  source="context", run_id=run_id, operation_id=doc)
        if asdict(saved) != reference:
            raise ValueError("Offloaded reference does not match its content")

    def _check_expiry(self, ref):
        expiry = self.expires_at(ref) if self.expires_at is not None else None
        if expiry is not None and self.clock() >= expiry:
            raise TimeoutError("Artifact expired")

    def region(self, reference, *, section=None, evidence=None, offset=0, size=None):
        """Read canonical JSON or a text entry from a sections/evidence map, in characters."""
        if section is not None and evidence is not None:
            raise ValueError("Choose a section or an evidence ID")
        size = self.page_chars if size is None else size
        if type(offset) is not int or offset < 0 or type(size) is not int or not 0 < size <= self.page_chars:
            raise ValueError("Invalid character range")
        record = self.read(reference)
        if section is None and evidence is None:
            text = _encode(record)
        else:
            group, key = ("sections", section) if section is not None else ("evidence", evidence)
            values = record.get(group) if isinstance(record, dict) else None
            if not isinstance(values, dict) or not isinstance(key, str) or not isinstance(values.get(key), str):
                raise LookupError("Missing text entry")
            text = values[key]
        if offset >= len(text):
            raise LookupError("Range not found")
        stop = offset + size
        return {"excerpt": text[offset:stop], "next_offset": stop if stop < len(text) else None}

    def read(self, reference):
        """Resolve and verify one pinned JSON artifact, including current access rights."""
        ref = ArtifactRef(**reference)
        if ref.version != 1 or ref.artifact_id != self.prefix + ref.sha256:
            raise PermissionError("Invalid offload reference")
        self._check_expiry(ref)
        return json.loads(self.store.read_text(ref))

    def excerpt(self, reference, anchor, *, before=40):
        """Find a literal in a pinned, authorized artifact. Always verify access first."""
        if not isinstance(anchor, str) or not anchor or not 0 <= before < self.page_chars:
            raise ValueError("Expected a nonempty anchor and bounded prefix")
        text = _encode(self.read(reference))
        start = text.find(anchor)
        if start < 0:
            raise LookupError("Evidence not found")
        left = max(0, start - before)
        return {"offset": left, "excerpt": text[left:left + self.page_chars]}

    def reader(self) -> Plugin:
        """Return an optional plugin that reads one bounded page from version one."""
        spec = ToolSpec("read_context_page", "Read a JSON excerpt starting at a character offset.", (
            Argument("artifact_id", str, "ID from an offloaded result"),
            Argument("offset", int, "Zero-based character offset"),
        ))

        def read_page(arguments, invocation):
            doc = arguments["artifact_id"]
            start = arguments["offset"]
            try:
                if not doc.startswith(self.prefix):
                    raise PermissionError("Unrelated artifact")
                ref = self.store.ref(doc, 1)
                if doc != self.prefix + ref.sha256:
                    raise PermissionError("Mismatched artifact")
                self._check_expiry(ref)
                body = self.store.read_text(ref)
            except TimeoutError as error:
                raise ToolFailure("artifact_expired") from error
            except (KeyError, PermissionError, ValueError) as error:
                raise ToolFailure("artifact_unavailable") from error
            if start < 0 or start >= len(body):
                raise ToolFailure("invalid_offset")
            stop = start + self.page_chars
            return {"excerpt": body[start:stop], "next_offset": stop if stop < len(body) else None}

        def setup(ctx):
            ctx.add_tool(Tool(spec, "context-page@1", read_page))

        return Plugin("context-reader", "0.1.0", setup)


def artifact_offloader(path, tenant_id, actor, page_chars=240, directory=None):
    """Use SQLite metadata and either inline bodies or a local file backend."""
    backend = FileBackend(Path(directory)) if directory is not None else None
    store = ArtifactStore(Path(path), tenant_id=tenant_id, actor=actor, backend=backend)
    return ArtifactOffloader(store, page_chars=page_chars)
