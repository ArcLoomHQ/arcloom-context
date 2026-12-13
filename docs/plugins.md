# 从使用插件到发布插件

## 先跑一次完整装配

相邻目录检出 `arcloom`、`arcloom-artifacts`、`arcloom-context` 和 [arcloom-context-retrieval](https://github.com/ArcLoomHQ/arcloom-context-retrieval)。在 `arcloom-context` 仓库根目录执行。

```shell
python -m pip install ../arcloom ../arcloom-artifacts . ../arcloom-context-retrieval
python examples/all_roles.py
```

预期 `11 1 1 r17`。11 个角色均经已安装的 Python 入口创建。一次压缩，一份原文落盘并回读，模型视图只有授权范围内的 r17。示例在临时目录完成，离线使用通用渲染器。

## 可以选择哪些实现

| 字段 | 已安装入口 | 常用参数和边界 |
| --- | --- | --- |
| providers | documents、memory | records 是包含 key 和 content 的字典列表。memory 需安装 sessions，提供 path、tenant_id、user_id、session、keys。也可直接传 `SessionRecall(chat)` 或 `PinnedArtifacts(store, refs)` |
| filters | permissions、expiry、sensitive、deduplicate | 按顺序运行。先核对 tenant_id、user_id 和 roles，再按 Unix 秒 expires_at 和字面 markers 过滤，最后去重 |
| retriever | keyword、vector、hybrid | 独立检索包。先过滤后取 k 条，向量默认使用离线字符特征，通过 Python 的 embed 可接入自己的向量服务 |
| ranker | query、metadata | 前者提升词语重叠项，后者按 field 选择 timestamp 或 importance，数值越大优先级越高 |
| compressor | excerpt、model | 前者按 width 裁剪。后者需 model 扩展和独立端点。需要合并历史轮次时用 `CompactTurns` 位置参数 |
| counter | utf8、tiktoken | 字节或指定 encoding。后者需 tokens 扩展和词表 |
| allocator | dynamic、fixed | 动态共享可用余额或按 ratios 固定分配。固定比例在必需项之后计算，未列来源的可选项不入选，总和至多为 1 |
| assembler | messages、template | 后者以 template 中唯一的 `{content}` 插入可选的文档、检索或产物文本，保持原角色和指令 |
| cache | local、prefix | capacity 控制有界缓存。prefix 以 block_chars 个字符为一块，用累计 SHA-256 复用相同前缀的字节计数 |
| offloader | artifacts | 需 artifacts 扩展。path、tenant_id、actor 指定元数据和作用域，directory 可改用文件正文。远端对象存储使用 `ArtifactOffloader(ArtifactStore(..., backend=S3Backend(client, bucket)))` |
| inspector | usage | 输出 saved、removed、compressed。可替换为自己的聚合函数，基础预算审计仍保留 |

`PermissionFilter` 要求 document、retrieved 和 artifact 具有匹配的 tenant_id 或显式 `public=True`。有租户标签时必须相符。有 user_id 时须精确相符，有 roles 时至少命中一个。其他已在宿主内授权的来源默认保留，带标签时仍检查。`SessionRecall` 从绑定的会话库取出租户和用户标签，组合权限过滤器时同时设置对应的 tenant_id 和 user_id。原始存储本身也要执行权限检查。`SensitiveFilter` 按不区分大小写的字面子串检查，命中可选项时移除整项，命中必需项或固定输入时抛出 `PermissionError`。这只覆盖配置的标记。插件与模型均应来自可信来源。

## 亲手写一个独立包

在新的空目录创建 `pyproject.toml` 与 `audit_plugin.py`。入口指向描述符，它告诉宿主这个工厂属于哪个角色、使用哪个版本。工厂接收配置，返回可调用的检查器。

```toml
[build-system]
requires = ["setuptools>=61"]
build-backend = "setuptools.build_meta"

[project]
name = "example-context-audit"
version = "0.1.0"
requires-python = ">=3.9"
dependencies = ["arcloom-context>=0.1.1,<0.2"]

[tool.setuptools]
py-modules = ["audit_plugin"]

[project.entry-points."arcloom.context.inspector"]
room = "audit_plugin:plugin"
```

```python
from arcloom_context import ContextPlugin


def create():
    def inspect(report):
        free = report["limit"] - report["reserve_output"] - report["used"]
        return {"remaining": free}
    return inspect


plugin = ContextPlugin("inspector", "room", "1", create)
```

在已安装宿主的虚拟环境内执行 `python -m pip wheel --no-deps . -w dist`，然后执行 `python -m pip install --no-index --find-links dist example-context-audit`。切换到该目录之外，新建并运行下列脚本。

```python
from arcloom.contracts import Context, Task
from arcloom_context import ContextPipeline

with ContextPipeline(limit=1200, reserve_output=100, inspector="room") as pipeline:
    plan = pipeline.prepare(Context(Task("id", "test"), (), ()), model=object(), run_id="one")
    assert plan.report["metrics"]["remaining"] == 1100 - plan.report["used"]
    print("room ok")
```

把 room 改成未安装的名字会在装配时失败。若有同名冲突，移除多余的发行包或重命名入口。换实现时须同步检查[契约](contracts.md)，不必修改内核。`ContextPipeline.from_config` 使用相同的字段和选择器，CLI 参考 [context.json](https://github.com/ArcLoomHQ/arcloom-cli/blob/main/examples/context.json)。

## 计量和真实模型边界

- `cache.hits`、`lookups`、`prefix_chars` 包含同一次准备中的多次试算，不能用来估算服务端账单。分词可能跨块合并，prefix 遇到其他计数器时自动退回整包精确缓存。最终请求始终独立复算，缓存不保存正文。这些统计不代表供应商 KV 缓存命中。
- `ModelCompressor(model, max_calls=1, max_chars=8000, max_output_tokens=160)` 对每次 prepare 独立限额，截取序列化载荷的前 max_chars 个字符，单独请求无工具模型。主任务的 steps 不含这些请求。`summary_model` 记录调用、裁剪、回退、已知输入与输出 Token、缺失用量的调用次数。汇总成本时需合计各步，缺失值留作未知。模型失败、要求调用工具或摘要无效时回退规则裁剪。摘要可能遗漏事实，关键证据请保留原文引用。
- 传入 `Use("model", {"model": "实际模型标识"})` 前，安装 `arcloom-chat-completions`，从环境设置 `ARCLOOM_SUMMARY_API_BASE` 和需要时的 `ARCLOOM_SUMMARY_API_KEY`。仅对允许发给该端点的资料启用。模型需按 ArcLoom 的 Chat Completions 协议返回 completed 回复。测试使用替代响应验证请求与失败路径。远程效果、计费和云存储需按各自服务单独验收。
- 直接注入的实例由应用管理生命周期。安装组件的选项参与配置摘要，原文不会进入组件名。来源、指标名、插件名和版本都会出现在 Trace，使用固定标签。变更直接注入的实现、参数或外部数据版本时更新管线 version。
