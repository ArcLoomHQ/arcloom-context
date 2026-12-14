# arcloom-context

在调用模型前组合资料、核算请求、压缩长结果并保留必要证据，提供 11 种可替换角色。

**Python 3.9+** · [版本 0.1.6](pyproject.toml) · [源码](src/) · [ArcLoom 内核](https://github.com/ArcLoomHQ/arcloom) · [Apache-2.0](LICENSE)

## 安装

在 [ArcLoomHQ](https://github.com/ArcLoomHQ) 下检出以下依赖仓库，与本仓库放在同一级目录。安装命令包含下方示例和测试所需的本地组件。

[arcloom](https://github.com/ArcLoomHQ/arcloom)、[arcloom-artifacts](https://github.com/ArcLoomHQ/arcloom-artifacts)、[arcloom-chat-completions](https://github.com/ArcLoomHQ/arcloom-chat-completions)

激活虚拟环境，在本仓库根目录执行。

```shell
python -m pip install ../arcloom ../arcloom-artifacts ../arcloom-chat-completions ".[test]"
```

## 快速开始

用通用渲染器检查输入和输出预留之和。将以下代码保存到临时目录下的 `demo.py`，用当前环境执行 `python demo.py`。

```python
from arcloom.contracts import Context, Task
from arcloom_context import ContextPipeline

view = Context(Task("q", "hello"), (), ())
with ContextPipeline(limit=2048, reserve_output=256) as policy:
    plan = policy.prepare(view, model=object(), run_id="demo")
    print(plan.report["counter"], plan.report["used"] + 256 <= 2048)
```

预期输出

```text
utf8-bytes@1 True
```

## 使用说明

需要精确引用时可用 `VerifiedEvidence(store, reference, anchor=..., required=[...])`，由 arcloom_context.sources 提供。按唯一锚点读取授权原文，拒绝找不到必要事实的输入，提取式摘要缺少原文依据时回退到原始段落。它不会判断自由改写的语义是否正确。

有时资料在组装完成后、模型请求之前被撤权。提供者可以实现 `revalidate(batch)`，对本次原始候选执行只读权限与版本复查。标准运行时会在最终模型请求前调用 ContextPlan 的复查函数。直接调用 prepare 的应用也要在使用结果前执行复查。外部索引和历史副本需要各自提供删除与撤权机制。

### 证据保护与选择解释

`ContextPipeline(explain=True, ...)` 为每项选择记录基于运行编号和条目键计算的标识、优先级与原因。禁止使用可识别用户的来源标签。`metadata={"preserve":["R-17"]}` 拒绝丢失指定文本的压缩结果，需要强制保留的条目还须 removable=False。字面比对不验证语义。`allocator="ranked-prefix"` 用二分试放连续高优先级前缀，适用于优先级严格优先的场景。`ranker=Use("phase", {"initial":{"document":30},"observed":{"tool":40}})` 按有无历史切换分数。`ArtifactOffloader.excerpt` 支持从指定版本按文字定位证据。

在模型调用前统一检查输入预算。可将任意提供 `prepare` 的策略装配到 ArcLoom 的 `Profile.context_policy`。Python 3.9+，默认路径只依赖 ArcLoom。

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

优先保留当前请求、系统指令、工具规格、最近一次工具观察和最近一条反馈。超限先压缩大工具结果，再从高到低放入可选项，同优先级优先最近的条目。预算不足时返回 `context_limit`，调用前会记录 `context_rejected`。原始状态、工具观察和会话历史仍用于复查。

### 按名称替换组件

从 0.1.1 起支持 11 个上下文扩展点。查看[接口、生命周期和版本](docs/contracts.md)及[开发与部署示例](docs/plugins.md)。运行以下代码前先安装发行包，单独把源码目录加入 `PYTHONPATH` 不会登记 Python 入口。

```python
from arcloom.contracts import Context, Task
from arcloom_context import ContextPipeline, Use

records = [{"key": "r17", "content": "退货期限 30 天", "metadata": {"tenant_id": "team"}}]
with ContextPipeline(
    limit=2048, reserve_output=256,
    providers=[Use("documents", {"records": records})],
    filters=[Use("permissions", {"tenant_id": "team"}), "expiry"],
    ranker="query", allocator="dynamic", assembler="template", cache="prefix", inspector="usage",
) as policy:
    plan = policy.prepare(Context(Task("id", "退货期限"), (), ()), model=object(), run_id="example")
    assert plan.context.references == {"r17": "Evidence: 退货期限 30 天"}
    assert sum(plan.report["breakdown"].values()) == plan.report["used"]
```

安装独立的 [arcloom-context-retrieval](https://github.com/ArcLoomHQ/arcloom-context-retrieval) 后，在上例加上 `retriever=Use("hybrid", {"k": 2})` 即可接入混合检索。完整组装与文件回读见 [all_roles.py](examples/all_roles.py)。

### 组合资料来源与处理步骤

```python
from arcloom.contracts import Context, Message, Task
from arcloom_context import CompactTurns, ContextItem, ContextPipeline, Deduplicate, RankByQuery

def policy_lookup(context):
    if "退货" in context.task.request:
        yield ContextItem("refund", "未拆封商品可在 30 天内退货。", source="document", priority=70)

pipeline = ContextPipeline(
    Deduplicate(), CompactTurns(keep=1, max_chars=100), RankByQuery(),
    providers=(policy_lookup,), limit=3000, reserve_output=400, version="returns-1",
)
context = Context(Task("id", "如何退货？"), (), (), messages=(
    Message("user", "商品未拆封"), Message("assistant", "收到"),
    Message("user", "查询政策"), Message("assistant", "好的"),
))
plan = pipeline.prepare(context, model=object(), run_id="example")
assert len(plan.context.messages) == 2
assert plan.context.references["earlier_turns"]["count"] == 1
assert "30" in plan.context.references["refund"]
```

- `providers` 中每个函数接收 `Context`，返回一组以唯一键标识的 `ContextItem`。自定义资料默认进入 `references`，支持 `priority`、`removable`、`compressible`。`turn`、`history`、`tool`、`feedback`、`skill`、`session` 留给已有字段。工具规格参与固定预算。
- 处理函数按传入顺序接收 `(context, items)`，返回新条目序列。可过滤可选资料、改优先级、替换摘要算法。删除受保护条目会引发配置错误。`CompactTurns` 默认对较早的可见轮次提取有长度上限的原文，`summarize=` 可传入接收问答字符串元组、返回文本的函数。它只处理本次请求。
- `SessionRecall(chat, hits=3)` 从指定会话分页检索已提交的旧轮次，按英文词和中文相邻双字匹配。把它放进 `providers` 并绑定相同会话。`RankByQuery` 影响入选顺序，最终组装保留原始顺序。`CachedCounter` 只缓存输入摘要对应的计数。
- 对于会话和可重试任务，调整自定义处理逻辑或参数后请更换 `version`。Trace 中的 `breakdown` 依次加入固定输入、工具描述和各类条目，记录每一步的费用增量。使用分词器时，JSON 请求体的本地计数与模型服务端处理角色和特殊标记的方式可能不同。

### 卸载与核对

安装同级目录的模型适配器和产物库，运行 [完整示例](examples/large_result.py)。它拦截一次包含 5 万个汉字的模拟工具结果和最终模型请求，检查摘要、分词与原文一致性。

```shell
python examples/large_result.py
```

将 `arcloom_context.offload.ArtifactOffloader(store)` 传入 `offloader=`。只有最终选入请求的卸载内容才会写入产物库。`offloader.read(ref)` 按原摘要取回完整 JSON。需要按页读取时，将 `offloader.reader()` 加入 Profile 的 `plugins`。`read_context_page` 只读取该身份下的卸载文档，`offset` 从 0 开始，`next_offset` 为空表示已到末尾。分页工具的调用仍由运行时校验和计数。

默认压缩器缩短长文本字段和列表，对模型视图加上 `_arcloom.truncated` 标记。完整的结构化结果留在运行状态中。领域依赖特定字段时可传 `compressor=` 保留必要证据。当前请求、系统指令、工具规格、最近一条工具观察和反馈以及会话中的唤醒输入都受到保护。

设置共享配额后，为辅助模型单独登记 `("summary", model.name)`。即使摘要失败并退回摘录，已发送但缺少用量的请求仍占预留额度。

启用 `explain=True` 会对过滤后、压缩后的候选依次试装，按组装顺序记录优先级、增量和剩余额度。丢弃项不扣款，不向计量器提交已过滤正文。逐项解释会额外渲染请求，批量运行默认关闭。

`ArtifactOffloader.region(ref, section="summary", offset=0, size=40)` 读取结果字典 `sections` 下的文本，也可用 `evidence="R-17"` 定位 `evidence` 下的字符串。不指定键时按规范 JSON 的字符取段。`expires_at(ref)` 由宿主返回到期秒数或 `None`。权限拒绝、过期和缺失分别抛出 `PermissionError`、`TimeoutError` 和 `LookupError`，页长受 `page_chars` 约束。

## 测试与验证

在仓库根目录运行[测试用例](tests/)。

```shell
python -m unittest discover -s tests -v
```

上面的快速示例和回归测试不需要远程模型凭据。提交问题时请附上 Python 版本、最小输入和预期结果，并删去本地凭据与用户数据。

## 许可证

本项目采用 [Apache License 2.0](LICENSE)，SPDX 标识为 `Apache-2.0`。
