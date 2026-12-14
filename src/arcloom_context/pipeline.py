"""Budget a copy of the final context after every before_model hook has run."""

from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
from typing import Mapping, Optional

from arcloom.contracts import Context, ContextOverflow, ContextPlan, Model

from .counters import TokenCounter, Utf8Bytes
from .contracts import Budget, Measurement
from .items import ContextItem, assemble, collect
from .plugins import Bindings
from .selection import DynamicAllocator, MessageAssembler, UsageInspector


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


def _index(items, protected):
    by_key = {}
    for item in items:
        if not isinstance(item, ContextItem):
            raise TypeError("Expected ContextItem")
        if item.key in by_key:
            raise ValueError("Duplicate context item key")
        by_key[item.key] = item
    for key, required in protected.items():
        if by_key.get(key) != required:
            raise ValueError("A processor changed a protected context item")
    protected.update({item.key: deepcopy(item) for item in by_key.values() if not item.removable})
    return by_key


def _validate_view(base, selected, view):
    if not isinstance(view, Context) or (view.task, view.tools, view.max_output_tokens) != (
        base.task, base.tools, base.max_output_tokens,
    ):
        raise ValueError("Assembler changed fixed context fields")
    required = assemble(base, (item for item in selected if not item.removable))
    for key, value in required.references.items():
        if key == "session" and isinstance(value, dict):
            actual = view.references.get(key)
            if isinstance(actual, dict) and all(k in actual and actual[k] == v for k, v in value.items()):
                continue
        if key not in view.references or view.references[key] != value:
            raise ValueError("Assembler changed protected references")
    for expected, actual in ((required.history, view.history), (required.messages, view.messages)):
        remaining = iter(actual)
        if not all(any(entry == match for entry in remaining) for match in expected):
            raise ValueError("Assembler changed protected evidence")


def _units(value):
    if type(value) is not int or value < 0:
        raise ValueError("Counter must return a nonnegative integer")
    return value


class ContextPipeline:
    """Prepare a model view. Use a with block when loading installed components."""

    def __init__(
        self, *processors, limit: int, reserve_output: int,
        counter: Optional[TokenCounter] = None, providers=(), compressor=None,
        offloader=None, version: str = "1", filters=(), retriever=None, ranker=None,
        allocator=None, assembler=None, cache=None, inspector=None, explain=False,
    ):
        if type(limit) is not int or type(reserve_output) is not int or not 0 < reserve_output < limit:
            raise ValueError("Expected a positive output reservation smaller than the total budget")
        if type(explain) is not bool:
            raise ValueError("Expected a boolean explain flag")
        self.explain = explain
        self.limit = limit
        self.reserve_output = reserve_output
        bindings = Bindings()
        with bindings.stack:
            self.providers = bindings.many("provider", providers)
            self.filters = bindings.many("filter", filters)
            self.retriever = bindings.bind("retriever", retriever)
            self.ranker = bindings.bind("ranker", ranker)
            self.processors = bindings.many("filter", processors)
            self.compressor = bindings.bind("compressor", Excerpt() if compressor is None else compressor)
            self.counter = bindings.bind("counter", Utf8Bytes() if counter is None else counter)
            self.allocator = bindings.bind("allocator", DynamicAllocator() if allocator is None else allocator)
            self.assembler = bindings.bind("assembler", MessageAssembler() if assembler is None else assembler)
            self.cache = bindings.bind("cache", cache)
            self.offloader = bindings.bind("offloader", offloader)
            self.inspector = bindings.bind("inspector", UsageInspector() if inspector is None else inspector)
            self.components = tuple(bindings.components)
            self.component_names = tuple(bindings.names)
            config = sha256(json.dumps([self.component_names, bindings.identities, self.explain]).encode()).hexdigest()
            self.name = f"context-pipeline@{version}/{self.counter.name}/{limit}/{reserve_output}/{config}"
            self._stack = bindings.stack.pop_all()

    @classmethod
    def from_config(cls, config):
        """Build a pipeline from a trusted JSON object of named components."""
        if not isinstance(config, dict):
            raise ValueError("Expected a context configuration object")
        return cls(**config)

    def __enter__(self):
        if self._stack is None:
            raise RuntimeError("Context pipeline is closed")
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self._stack is not None:
            stack, self._stack = self._stack, None
            stack.close()

    def validate_session(self, session):
        for component in self.components:
            check = getattr(component, "validate_session", None)
            if check is not None:
                check(session)

    def _assemble(self, base, items):
        selected = tuple(items)
        view = self.assembler(deepcopy(base), deepcopy(selected))
        _validate_view(base, selected, view)
        return view

    def _process(self, original, base, decisions):
        items = collect(original)
        guards = []
        for provider in self.providers:
            batch = tuple(provider(deepcopy(original)))
            check = getattr(provider, "revalidate", None)
            if check is not None:
                guards.append((check, deepcopy(batch)))
            items.extend(deepcopy(batch))
        protected = {}
        by_key = _index(items, protected)
        collected = len(items)
        for stage in (*self.filters, self.retriever, self.ranker, *self.processors):
            if stage is None:
                continue
            visible = assemble(base, by_key.values()) if self.filters else original
            previous = by_key
            by_key = _index(stage(deepcopy(visible), tuple(by_key.values())), protected)
            if self.explain:
                for key in previous.keys() - by_key.keys():
                    decisions[key] = "filtered" if stage is not self.retriever else "not_retrieved"
        return by_key, collected, guards

    def prepare(self, context: Context, *, model: Model, run_id: str) -> ContextPlan:
        """Choose a subset, check final wire cost independently, then commit offloads."""
        if self._stack is None:
            raise RuntimeError("Context pipeline is closed")
        output = self.reserve_output
        if context.max_output_tokens is not None:
            output = min(output, context.max_output_tokens)
        original = replace(deepcopy(context), max_output_tokens=output)
        base = assemble(original, ())
        renderer = getattr(model, "render_request", render_context)
        stats = {"hits": 0, "lookups": 0, "prefix_chars": 0}

        def cost(view):
            request = renderer(view)
            if self.cache is None:
                return _units(self.counter(request))
            result = self.cache.measure(request, self.counter)
            if not isinstance(result, Measurement) or type(result.hit) is not bool:
                raise ValueError("Invalid cache measurement")
            if _units(result.prefix_chars) > len(request):
                raise ValueError("Invalid cache prefix")
            stats["lookups"] += 1
            stats["hits"] += int(result.hit)
            stats["prefix_chars"] += result.prefix_chars
            return _units(result.units)

        decisions = {}
        by_key, collected, guards = self._process(original, base, decisions)
        def revalidate():
            try:
                return all(check(batch) for check, batch in guards)
            except (KeyError, PermissionError):
                return False

        if guards and not revalidate():
            raise PermissionError("Source access changed during retrieval")
        available = self.limit - self.reserve_output
        used = cost(self._assemble(base, by_key.values()))
        report = {
            "components": list(self.component_names),
            "limit": self.limit, "reserve_output": self.reserve_output, "counter": self.counter.name,
            "rendering": "adapter" if hasattr(model, "render_request") else "generic",
            "before": used if self.filters else cost(original), "assembled": used,
            "collected": collected, "processed": len(by_key), "compressed": 0, "offloaded": 0,
            "cache": stats,
        }
        compressed, pending, used = self._compress(base, by_key, cost, used, available, report)
        selected = self._select(base, by_key, cost, available, report)
        final = self._assemble(base, selected)
        used = _units(self.counter(renderer(final)))
        kept = {item.key for item in selected}
        dropped = Counter(item.source for key, item in by_key.items() if key not in kept)
        report.update(
            used=used, dropped=dict(dropped), kept=dict(Counter(item.source for item in selected)),
            compressed=len(compressed & kept),
        )
        if used > available:
            raise ContextOverflow(report)
        report["breakdown"] = self._breakdown(base, selected, cost)
        if sum(report["breakdown"].values()) != used:
            raise ValueError("Inconsistent assembly or cached count")
        report["offloaded"] = len(kept.intersection(pending))
        if self.explain:
            for key in by_key:
                decisions[key] = ("budget" if key not in kept else
                                  "compressed" if key in compressed else "retained")
            # Charge each retained prefix in assembly order. Rejected candidates
            # are trial additions only. Never render filtered inputs to price them.
            prefix = []
            running = cost(self._assemble(base, ()))
            rows = {}
            for position, (key, item) in enumerate(by_key.items(), 1):
                trial = cost(self._assemble(base, [*prefix, item]))
                rows[key] = {"priority": item.priority, "position": position, "delta": trial - running,
                             "remaining_before": available - running}
                if key in kept:
                    prefix.append(item)
                    running = trial
                rows[key]["remaining_after"] = available - running
            report["selection"] = [
                {"id": sha256((run_id + "\0" + key).encode()).hexdigest()[:16], "reason": decisions[key],
                 **rows.get(key, {"priority": None})}
                for key in sorted(decisions)
            ]
        metrics = self.inspector(deepcopy(report))
        if not isinstance(metrics, Mapping) or not all(
            isinstance(key, str) and type(value) is int for key, value in metrics.items()
        ):
            raise ValueError("Inspector must return named integer metrics")
        report["metrics"] = dict(metrics)
        if pending and guards and not revalidate():
            raise PermissionError("Source access changed during compression")
        for key, (result, reference) in pending.items():
            if key in kept:
                self.offloader.persist(result, reference, run_id)
        return ContextPlan(final, report, revalidate if guards else None)

    def _compress(self, original, by_key, cost, used, available, report):
        factory = getattr(self.compressor, "for_request", None)
        compressor = self.compressor if factory is None else factory(report)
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
            preview = compressor(deepcopy(data))
            facts = item.metadata.get("preserve", ())
            if not isinstance(facts, (tuple, list)) or any(not isinstance(t, str) or not t for t in facts):
                raise ValueError("Expected literal evidence strings")
            if facts and any(t not in json.dumps(preview, ensure_ascii=False) for t in facts):
                report["evidence_rejected"] = report.get("evidence_rejected", 0) + 1
                continue
            if item.source == "tool" and not isinstance(preview, Mapping):
                raise TypeError("Compressed tool result must be a mapping")
            if self.offloader is None and preview == data:
                continue
            if self.offloader is not None:
                ref = self.offloader.reference(data)
                metadata = {"truncated": True, "artifact": ref}
                if not isinstance(preview, dict):
                    preview = {"excerpt": preview}
                preview = {**preview, "_arcloom": metadata}
            by_key[item.key] = _replace_payload(item, preview)
            smaller = cost(self._assemble(original, by_key.values()))
            if self.offloader is not None and smaller > available and not item.removable and not facts:
                required = (entry for entry in by_key.values() if not entry.removable)
                if cost(self._assemble(original, required)) > available:
                    by_key[item.key] = _replace_payload(item, {"_arcloom": metadata})
                    smaller = cost(self._assemble(original, by_key.values()))
            if smaller >= used:
                by_key[item.key] = item
                continue
            used = smaller
            compressed.add(item.key)
            if self.offloader is not None:
                pending[item.key] = (data, ref)
        return compressed, pending, used

    def _select(self, base, by_key, cost, available, report):
        def subset(keys):
            keys = tuple(keys)
            chosen = set(keys)
            if len(keys) != len(chosen) or not chosen.issubset(by_key):
                raise ValueError("Allocator returned duplicate or unknown keys")
            return tuple(item for key, item in by_key.items() if key in chosen)

        def measure(keys):
            return cost(self._assemble(base, subset(keys)))

        mandatory = {item.key for item in by_key.values() if not item.removable}
        required = measure(mandatory)
        if required > available:
            raise ContextOverflow({**report, "required": required})
        keys = self.allocator(deepcopy(tuple(by_key.values())), Budget(available, measure))
        selected = subset(keys)
        if not mandatory.issubset(item.key for item in selected):
            raise ValueError("Allocator removed a protected item")
        return selected

    def _breakdown(self, original, selected, cost):
        base = self._assemble(original, ())
        fixed = cost(replace(base, tools=()))
        running = cost(base)
        breakdown = {"request": fixed, "tool_specs": running - fixed}
        sources = list(dict.fromkeys(item.source for item in selected))
        for index, source in enumerate(sources):
            subtotal = cost(self._assemble(original, (item for item in selected if item.source in sources[:index + 1])))
            breakdown["items." + source] = subtotal - running
            running = subtotal
        return breakdown
