"""Default selection, assembly and inspection strategies for API 1."""

import math
from dataclasses import replace

from .items import assemble


class DynamicAllocator:
    """Spend the shared remainder in priority order. Prefer recent ties."""

    name = "dynamic@1"

    def __call__(self, items, budget):
        keys = {item.key for item in items}
        if budget.measure(keys) <= budget.available:
            return keys
        keep = {item.key for item in items if not item.removable}
        for item in sorted(reversed(items), key=lambda item: item.priority, reverse=True):
            if item.removable and budget.measure(keep | {item.key}) <= budget.available:
                keep.add(item.key)
        return keep


class MessageAssembler:
    name = "messages@1"

    def __call__(self, base, items):
        return assemble(base, items)


class UsageInspector:
    """Report savings in the configured counter's unit, relative to the full assembly."""

    name = "usage@1"

    def __call__(self, report):
        return {"saved": report["assembled"] - report["used"],
                "removed": report["processed"] - sum(report["kept"].values()),
                "compressed": report["compressed"]}


class FixedRatioAllocator:
    """Hard upper bounds on each source's marginal cost. No borrowing across sources."""

    name = "fixed@1"

    def __init__(self, ratios):
        if not isinstance(ratios, dict) or not ratios or any(
            not isinstance(key, str) or type(value) not in (int, float) or
            not math.isfinite(value) or not 0 <= value <= 1 for key, value in ratios.items()
        ) or math.fsum(ratios.values()) > 1:
            raise ValueError("Source ratios must be nonnegative and sum to at most one")
        self.ratios = dict(ratios)

    def __call__(self, items, budget):
        keep = {item.key for item in items if not item.removable}
        used = budget.measure(keep)
        remaining = {key: int((budget.available - used) * share) for key, share in self.ratios.items()}
        for item in sorted(reversed(items), key=lambda item: item.priority, reverse=True):
            if item.removable and item.source in remaining:
                trial = budget.measure(keep | {item.key})
                delta = max(0, trial - used)
                if delta <= remaining[item.source] and trial <= budget.available:
                    keep.add(item.key)
                    remaining[item.source] -= delta
                    used = trial
        return keep


class TemplateAssembler:
    """Format document content as data, never as system instructions."""

    name = "template@1"

    def __init__(self, template="Evidence: {content}", sources=("document", "retrieved", "artifact")):
        if not isinstance(template, str) or template.count("{content}") != 1:
            raise ValueError("Expected exactly one {content} placeholder")
        self.template = template
        self.sources = frozenset(sources)

    def __call__(self, base, items):
        return assemble(base, (
            replace(item, content=self.template.replace("{content}", item.content))
            if item.removable and item.source in self.sources and isinstance(item.content, str)
            else item for item in items
        ))


class PrefixAllocator:
    """Fit an ordered prefix of the priority list using logarithmic full-view trials."""

    name = "ranked-prefix@1"

    def __call__(self, items, budget):
        required = {item.key for item in items if not item.removable}
        ordered = [item.key for item in sorted(reversed(items), key=lambda x: -x.priority) if item.removable]
        low, high = 0, len(ordered)
        while low < high:
            mid = (low + high + 1) // 2
            if budget.measure(required.union(ordered[:mid])) <= budget.available:
                low = mid
            else:
                high = mid - 1
        return required.union(ordered[:low])


class PhaseRanker:
    """Use application-defined priority weights before and after tool evidence arrives."""

    name = "phase@1"

    def __init__(self, initial, observed):
        if not all(isinstance(table, dict) and all(type(v) is int for v in table.values())
                   for table in (initial, observed)):
            raise ValueError("Expected integer weights by source")
        self.initial, self.observed = dict(initial), dict(observed)

    def __call__(self, context, items):
        weights = self.observed if context.history else self.initial
        return tuple(replace(item, priority=item.priority + weights.get(item.source, 0))
                     if item.removable else item for item in items)
