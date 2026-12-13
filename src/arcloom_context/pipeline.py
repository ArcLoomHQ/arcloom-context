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


def render_context(context: Context) -> str:
    """Generic fallback for models which have no request serializer."""
    return json.dumps(asdict(context), ensure_ascii=False, default=lambda item: item.__name__)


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
        if preview != result:
            return {**preview, "_arcloom": {"truncated": True}}
        return result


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
        self.name = f"context-pipeline@{version}/{self.counter.name}/{limit}/{reserve_output}"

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
        before = cost(original)
        used = cost(assemble(original, items))
        report = {
            "limit": self.limit, "reserve_output": self.reserve_output, "counter": self.counter.name,
            "rendering": "adapter" if hasattr(model, "render_request") else "generic",
            "before": before, "assembled": used, "collected": collected, "processed": len(items),
            "compressed": 0, "offloaded": 0,
        }
        compressed = set()
        pending = {}
        candidates = sorted(
            (item for item in items if item.compressible and item.source == "tool"),
            key=lambda item: item.priority,
        )
        for item in candidates:
            if used <= available:
                break
            observation = item.content
            preview = self.compressor(deepcopy(observation.result))
            if preview == observation.result:
                continue
            if self.offloader is not None:
                ref = self.offloader.reference(observation.result)
                preview = {**preview, "_arcloom": {"truncated": True, "artifact": ref}}
            by_key[item.key] = replace(item, content=replace(observation, result=preview))
            smaller = cost(assemble(original, by_key.values()))
            if smaller >= used:
                by_key[item.key] = item
                continue
            used = smaller
            compressed.add(item.key)
            if self.offloader is not None:
                pending[item.key] = (observation.result, ref)

        selected = list(by_key.values())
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

        final = assemble(original, selected)
        used = cost(final)
        kept = {item.key for item in selected}
        report.update(
            used=used, dropped=dict(dropped), kept=dict(Counter(item.source for item in selected)),
            compressed=len(compressed & kept),
        )
        if used > available:
            raise ContextOverflow(report)
        for key, (result, reference) in pending.items():
            if key in kept:
                self.offloader.persist(result, reference, run_id)
                report["offloaded"] += 1
        return ContextPlan(final, report)
