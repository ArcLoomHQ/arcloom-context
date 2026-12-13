"""Run all eleven installed roles without credentials or an external model."""

from pathlib import Path
from tempfile import TemporaryDirectory

from arcloom.contracts import Context, Observation, Task
from arcloom_context import ContextPipeline, Use


def demonstrate(folder):
    records = [
        {"key": "r17", "content": "退货期限 30 天", "metadata": {"tenant_id": "team"}},
        {"key": "r18", "content": "退货期限 90 天", "metadata": {"tenant_id": "other"}},
    ]
    data = {"body": "文" * 25000}
    view = Context(Task("id", "退货期限"), (Observation("lookup", data),), ())
    storage = {"path": str(folder / "ledger.sqlite"), "directory": str(folder / "files"),
               "tenant_id": "team", "actor": "demo"}
    with ContextPipeline(
        limit=2048, reserve_output=256,
        providers=[Use("documents", {"records": records})],
        filters=[Use("permissions", {"tenant_id": "team"})],
        retriever=Use("hybrid", {"k": 1}), ranker="query", compressor="excerpt",
        counter="utf8", allocator="dynamic", assembler="template", cache="prefix",
        offloader=Use("artifacts", storage), inspector="usage",
    ) as policy:
        plan = policy.prepare(view, model=object(), run_id="demo")
        report = plan.report
        assert len(report["components"]) == 11
        assert plan.context.references == {"r17": "Evidence: 退货期限 30 天"}
        ref = plan.context.history[0].result["_arcloom"]["artifact"]
        assert policy.offloader.read(ref) == data
        assert report["used"] + report["reserve_output"] <= report["limit"]
        print(len(report["components"]), report["compressed"], report["offloaded"], "r17")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        demonstrate(Path(temp))
