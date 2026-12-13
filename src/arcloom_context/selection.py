"""Default selection, assembly and inspection strategies for API 1."""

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
