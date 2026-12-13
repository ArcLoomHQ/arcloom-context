"""Optional selection steps. Source order survives filtering and relevance scoring."""

from __future__ import annotations

import heapq
import json
import re
from dataclasses import asdict, is_dataclass, replace

from .items import ContextItem


def _terms(text):
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*|[\u3400-\u9fff]+", text.casefold())
    terms = set()
    for word in words:
        if "\u3400" <= word[0] <= "\u9fff" and len(word) > 1:
            terms.update(word[index:index + 2] for index in range(len(word) - 1))
        elif len(word) >= 3:
            terms.add(word)
    return terms


def _content(item):
    if item.source == "turn":
        return "\n".join(message.role + ": " + message.content for message in item.content)
    if isinstance(item.content, str):
        return item.content
    return json.dumps(item.content, ensure_ascii=False, sort_keys=True,
                      default=lambda value: asdict(value) if is_dataclass(value) else str(value))


class Deduplicate:
    """Keep the highest-priority copy of repeated turns or retrieved documents."""

    name = "deduplicate@1"

    def __init__(self, sources=("turn", "document", "retrieved")):
        self.sources = frozenset(sources)

    def __call__(self, context, items):
        winners = {}
        for item in items:
            if item.source not in self.sources:
                continue
            key = (item.source, _content(item))
            prior = winners.get(key)
            if prior is None or (not item.removable, item.priority) >= (not prior.removable, prior.priority):
                winners[key] = item
        for item in items:
            if (not item.removable or item.source not in self.sources
                    or winners[(item.source, _content(item))] is item):
                yield item


class RankByQuery:
    """Promote items matching the current request, keeping conversation order intact."""

    name = "query-overlap@1"

    def __init__(self, boost: int = 30):
        self.boost = boost

    def __call__(self, context, items):
        query = _terms(context.task.request)
        for item in items:
            if item.removable and query and item.source in ("turn", "document", "reference", "retrieved"):
                matches = len(query & _terms(_content(item)))
                if matches:
                    item = replace(item, priority=item.priority + self.boost * matches)
            yield item


class CompactTurns:
    """Condense earlier visible turns into a bounded, per-request summary."""

    name = "compact-turns@1"

    def __init__(self, keep: int = 3, max_chars: int = 400, summarize=None):
        if type(keep) is not int or keep < 0 or type(max_chars) is not int or max_chars < 1:
            raise ValueError("Invalid summary limits")
        self.keep = keep
        self.max_chars = max_chars
        self.summarize = summarize

    def __call__(self, context, items):
        turns = [item for item in items if item.source == "turn" and item.removable]
        older = turns[:max(0, len(turns) - self.keep)]
        if not older:
            return items
        lines = tuple(_content(item) for item in older)
        if self.summarize is None:
            width = max(1, self.max_chars // len(lines) - 1)
            summary = "\n".join(line[:width] for line in lines)
        else:
            summary = self.summarize(lines)
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("Expected a nonempty text summary")
        merged = ContextItem(
            "earlier_turns", {"count": len(lines), "excerpt": summary[:self.max_chars]},
            source="summary", priority=35,
        )
        removed = {item.key for item in older}
        return (merged, *(item for item in items if item.key not in removed))


class SessionRecall:
    """Retrieve matching past turns from the explicitly bound session."""

    name = "session-recall@1"

    def __init__(self, session, *, hits: int = 3, excerpt_chars: int = 240):
        if type(hits) is not int or hits < 1 or type(excerpt_chars) is not int or excerpt_chars < 1:
            raise ValueError("Invalid retrieval limits")
        self.session = session
        self.hits = hits
        self.excerpt_chars = excerpt_chars

    def validate_session(self, session):
        if session.scope != self.session.scope or session.store.path != self.session.store.path:
            raise PermissionError("History provider belongs to a different session")

    def __call__(self, context):
        query = _terms(context.task.request)
        if not query:
            return ()
        visible = {(a.content, b.content) for a, b in zip(context.messages, context.messages[1:])
                   if a.role == "user" and b.role == "assistant"}

        def candidates():
            after = 0
            while True:
                batch = self.session.history(after=after, limit=100)
                if not batch:
                    break
                for turn in batch:
                    if turn.status not in ("completed", "needs_input") or turn.answer is None:
                        continue
                    if (turn.request, turn.answer) in visible:
                        continue
                    text = turn.request + "\n" + turn.answer
                    score = len(query & _terms(text))
                    if score:
                        yield score, turn.number, text
                after = batch[-1].number

        winners = heapq.nlargest(self.hits, candidates())
        metadata = {
            key: getattr(self.session.store, key)
            for key in ("tenant_id", "user_id") if hasattr(self.session.store, key)
        }
        return tuple(
            ContextItem(f"recall_{number}", {"turn": number, "excerpt": text[:self.excerpt_chars]},
                        source="retrieved", priority=55 + score, metadata=dict(metadata))
            for score, number, text in reversed(winners)
        )
