# arcloom-context

在模型调用前统一检查输入预算。可将任意提供 `prepare` 的策略装配到 ArcLoom 的 `Profile.context_policy`。Python 3.9+，默认路径只依赖 ArcLoom。

```shell
python -m pip install ../arcloom .
python -m unittest discover -s tests -v
```

```python
from arcloom import Profile
from arcloom.contracts import Decision, Reply, Task
from arcloom_context import ContextPipeline


class Echo:
    name = "offline"

    def decide(self, context):
        return Decision(Reply(context.task.request))


policy = ContextPipeline(limit=4096, reserve_output=512)
events = []
host = Profile("example", model=Echo(), context_policy=policy).build(events.append)
assert host.run(Task("one", "请概括本次讨论")).status == "completed"
report = next(e.details["budget"] for e in events if e.kind == "context_built")
assert report["used"] + report["reserve_output"] <= report["limit"]
```

模型若提供 `render_request(context)`，策略每次用该方法计量即将发送的 JSON。其他模型使用通用 Context 序列化估算。内置计数器按 UTF-8 字节计费，`reserve_output` 用于预留输出并限制支持该字段的模型。要按特定编码计量，安装 `tokens` 扩展并传入 `TiktokenCounter("cl100k_base")`，首次获取词表需要联网。供应商对聊天消息的实际编码可能有差异，请用返回的 `usage` 校准。

优先保留当前请求、系统指令、工具规格、最近一次工具观察和最近一条反馈。超限先压缩大工具结果，再按优先级和时间移除可选项。预算不足时返回 `context_limit`，调用前会记录 `context_rejected`。原始状态、工具观察和会话历史仍用于复查。
