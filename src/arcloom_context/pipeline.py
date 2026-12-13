"""Budget a copy of the final context after every before_model hook has run."""

from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, replace
from typing import Optional

from arcloom.contracts import Context, ContextOverflow, ContextPlan, Model

from .counters import TokenCounter, Utf8Bytes
from .items import assemble, collect


def _encode_type(value):
    if isinstance(value, type):
        return value.__name__
    raise TypeError("The generic context renderer expects JSON-compatible data")


def render_context(context: Context) -> str:
    """Generic fallback for models which have no request serializer."""
    return json.dumps(asdict(context), ensure_ascii=False, default=_encode_type)


def _preview(value, width):
    if isinstance(value, str):
        return value if len(value) <= width else value[:width] + "…"
    if isinstance(value, (list, tuple)):
        return type(value)(_preview(item, width) for item in value[:3])
    if isinstance(value, dict):
        return {key: _preview(item, width) for key, item in value.items()}
    return value


class Excerpt:
    """Shorten long text fields and lists while retaining small scalar evidence."""

    name = "excerpt@1"

    def __init__(self, width: int = 160):
        if type(width) is not int or width < 1:
            raise ValueError("Excerpt width must be positive")
        self.width = width

    def __call__(self, result):
        preview = _preview(result, self.width)
        if preview != result and isinstance(preview, dict):
            return {**preview, "_arcloom": {"truncated": True}}
        return preview


def _replace_payload(item, payload):
    if item.source == "tool":
        return replace(item, content=replace(item.content, result=payload))
    return replace(item, content=payload)


class ContextPipeline:
    """Select and compact a model view, then remeasure the complete rendered request."""

    def __init__(
        self, *processors, limit: int, reserve_output: int,
        counter: Optional[TokenCounter] = None, providers=(), compressor=None,
        offloader=None, version: str = "1",
    ):
        if type(limit) is not int or type(reserve_output) is not int or not 0 < reserve_output < limit:
            raise ValueError("Expected a positive output reservation smaller than the total budget")
        self.limit = limit
        self.reserve_output = reserve_output
        self.counter = counter if counter is not None else Utf8Bytes()
        self.providers = tuple(providers)
        self.processors = processors
        self.compressor = compressor if compressor is not None else Excerpt()
        self.offloader = offloader
        self.components = (*self.providers, *self.processors, self.compressor)
        if offloader is not None:
            self.components += (offloader,)
        self.component_names = tuple(getattr(part, "name", type(part).__name__) for part in self.components)
        self.name = f"context-pipeline@{version}/{self.counter.name}/{limit}/{reserve_output}/" + ",".join(self.component_names)

    def validate_session(self, session):
        """Check explicitly bound data sources when installing this policy in a session."""
        for component in self.components:
            check = getattr(component, "validate_session", None)
            if check is not None:
                check(session)

    def prepare(self, context: Context, *, model: Model, run_id: str) -> ContextPlan:
        """Return selected input and accounting or raise ContextOverflow before dispatch."""
        output = self.reserve_output
        if context.max_output_tokens is not None:
            output = min(output, context.max_output_tokens)
        original = replace(deepcopy(context), max_output_tokens=output)
        renderer = getattr(model, "render_request", render_context)

        def cost(view):
            value = self.counter(renderer(view))
            if type(value) is not int or value < 0:
                raise ValueError("Counter must return a nonnegative integer")
            return value

        before = cost(original)
        items = collect(original)
        for provider in self.providers:
            items.extend(provider(deepcopy(original)))
        if len({item.key for item in items}) != len(items):
            raise ValueError("Duplicate context item key")
        collected = len(items)
        protected = {item.key: deepcopy(item) for item in items if not item.removable}
        for processor in self.processors:
            items = list(processor(deepcopy(original), tuple(items)))
        by_key = {item.key: item for item in items}
        if len(by_key) != len(items):
            raise ValueError("Duplicate context item key")
        for key, required in protected.items():
            if by_key.get(key) != required:
                raise ValueError("A processor changed a protected context item")

        available = self.limit - self.reserve_output
        used = cost(assemble(original, items))
        report = {
            "components": list(self.component_names),
            "limit": self.limit, "reserve_output": self.reserve_output, "counter": self.counter.name,
            "rendering": "adapter" if hasattr(model, "render_request") else "generic",
            "before": before, "assembled": used, "collected": collected, "processed": len(items),
            "compressed": 0, "offloaded": 0,
        }
        compressed, pending, used = self._compress(original, by_key, cost, used, available)
        selected, dropped = self._select(original, list(by_key.values()), cost, used, available, report)
        final = assemble(original, selected)
        used = cost(final)
        kept = {item.key for item in selected}
        report.update(
            used=used, dropped=dict(dropped), kept=dict(Counter(item.source for item in selected)),
            compressed=len(compressed & kept),
        )
        if used > available:
            raise ContextOverflow(report)
        report["breakdown"] = self._breakdown(original, selected, cost)
        for key, (result, reference) in pending.items():
            if key in kept:
                self.offloader.persist(result, reference, run_id)
                report["offloaded"] += 1
        return ContextPlan(final, report)

    def _compress(self, original, by_key, cost, used, available):
        compressed = set()
        pending = {}
        candidates = sorted(
            (item for item in by_key.values() if item.compressible),
            key=lambda item: item.priority,
        )
        for item in candidates:
            if used <= available:
                break
            data = item.content.result if item.source == "tool" else item.content
            preview = self.compressor(deepcopy(data))
            if self.offloader is None and preview == data:
                continue
            if self.offloader is not None:
                ref = self.offloader.reference(data)
                metadata = {"truncated": True, "artifact": ref}
                if not isinstance(preview, dict):
                    preview = {"excerpt": preview}
                preview = {**preview, "_arcloom": metadata}
            by_key[item.key] = _replace_payload(item, preview)
            smaller = cost(assemble(original, by_key.values()))
            if self.offloader is not None and smaller > available and not item.removable:
                required = (entry for entry in by_key.values() if not entry.removable)
                if cost(assemble(original, required)) > available:
                    by_key[item.key] = _replace_payload(item, {"_arcloom": metadata})
                    smaller = cost(assemble(original, by_key.values()))
            if smaller >= used:
                by_key[item.key] = item
                continue
            used = smaller
            compressed.add(item.key)
            if self.offloader is not None:
                pending[item.key] = (data, ref)
        return compressed, pending, used

    @staticmethod
    def _select(original, selected, cost, used, available, report):
        dropped = Counter()
        if used > available:
            keep = {item.key for item in selected if not item.removable}
            mandatory = assemble(original, (item for item in selected if item.key in keep))
            required = cost(mandatory)
            if required > available:
                raise ContextOverflow({**report, "required": required})
            candidates = sorted(
                reversed(selected), key=lambda entry: entry.priority, reverse=True,
            )
            for item in candidates:
                if item.removable:
                    keep.add(item.key)
                    trial = assemble(original, (part for part in selected if part.key in keep))
                    if cost(trial) > available:
                        keep.remove(item.key)
                        dropped[item.source] += 1
            selected = [item for item in selected if item.key in keep]
        return selected, dropped

    @staticmethod
    def _breakdown(original, selected, cost):
        base = assemble(original, ())
        fixed = cost(replace(base, tools=()))
        running = cost(base)
        breakdown = {"request": fixed, "tool_specs": running - fixed}
        sources = list(dict.fromkeys(item.source for item in selected))
        for index, source in enumerate(sources):
            subtotal = cost(assemble(original, (item for item in selected if item.source in sources[:index + 1])))
            breakdown["items." + source] = subtotal - running
            running = subtotal
        return breakdown
