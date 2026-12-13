# 上下文插件契约 v1

每个角色都能独立实现。Python 的 `Protocol` 描述调用方式，作者无需继承基类。一次准备先复制输入，处理过程中以唯一的 `ContextItem.key` 指代一份原子内容。`metadata` 供策略使用，默认组装器不会把它拼入提示词。`removable=False` 表示必须保留，`compressible=True` 单独授权压缩载荷。

| 角色 | 输入 → 返回 | 约束 |
| --- | --- | --- |
| ContextProvider | Context → 多个 ContextItem | 只读来源，键不能与已有项冲突 |
| ContextFilter | Context、条目元组 → 多个条目 | 先授权，再检索。不得静默丢弃必需项 |
| ContextRetriever | 同上 | 从允许的条目选择候选，保留非目标来源 |
| ContextRanker | 同上 | 调整 priority，值大优先，保持原对话次序 |
| ContextCompressor | 单份载荷 → 新载荷 | 工具结果须返回映射。只采纳整包变小的版本 |
| TokenCounter | 完整序列化字符串 → 非负整数 | 声明 name，包括单位或分词表。相同输入应返回相同结果 |
| BudgetAllocator | 条目元组、Budget → 键序列 | available 已扣输出预留。用 measure(keys) 计整包，返回必需键和能容纳的可选键 |
| ContextAssembler | 空白视图、选中项 → Context | 保留任务、工具定义、输出上限、必需证据。试算会重复调用，保持无副作用 |
| ContextCache | measure(request, counter) → Measurement | 相同计数器相同输入必须精确。hit 记录复用，prefix_chars 按字符计 |
| ContextOffloader | reference(data)、persist(data, ref, run_id)、read(ref) | 先算引用，选中后幂等落盘，按权限和完整性校验回读 |
| ContextInspector | 统计副本 → 字符串到整数的映射 | 仅输出聚合统计，禁止把原文、用户标识或密钥写入指标名 |

宿主持有每次请求的临时状态。直接传入的对象由调用方关闭，按名创建的实例由管线按创建的逆序关闭，包括装配中途失败。跨请求共享时，插件作者要隔离作用域并保护可变状态。生命周期、调用签名或语义发生不兼容变化时升级宿主 API 主版本；插件版本记录实现差异，发行包版本记录安装内容。直接注入且参数有变化时，显式更新管线 `version`，避免沿用旧会话的配置标识。
