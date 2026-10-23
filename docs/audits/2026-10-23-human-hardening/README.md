# human 唯一构建链路：根因修复与最终回执

日期：2026-10-23。起点为 `c7409f02`，开始时工作区干净。本轮取消“保留旧 AI 构建模式”，只维护人工评审原文与规则组织；保留原始 OpenReview、历史配置、快照和实验结果。没有启动真实 embedding、M★ 搜索、正式审稿或 CoCo，没有推送。

结论分为三类：下表及分项报告中的已复现问题已修复；列出的契约在本次检查范围内未发现其他问题；真实来源家族、模型计量及效果仍缺证据。离线测试通过不表示不存在任何漏洞。

## 唯一入口与删除范围

正式入口仍为 `python -m agentreview.research_v2 shared-experiment`，但协议加载必须显式 `memory_source.mode=human`，具有正式来源、家族/评价身份、完整模型参数和 token 校准证据。配置缺项、旧模式和旧快照直接拒绝，不自动迁移。

唯一构建调用链：`APISharedBackend._human_build → build_human_memory → organize_source → 宿主 materialize_human_snapshot`。F 与 E 使用同一 corpus 和构建链路，只有 organize 代码不同；N 使用显式无记忆身份。正常五角色审稿、Meta、M★ 反思、当前论文 S2 和原 CoCo 评分继续存在。

- 删除 `_bootstrap`、AI 五角色 build、KnowledgeItem induction、旧 SQLite/vector/候选内部状态恢复实现，以及三种旧 seed 和独立 `no_memory.py` seed 文件。N 不再依赖旧构建 seed。
- `memory.py` 只维护 human 读取和注册；旧 build 函数名仅作为明确抛错的墓碑入口，不包含构建实现。TaskAgent 的旧 induction 入口同样明确拒绝。
- 删除旧构建配置分支、默认模式与旧验证 smoke；generation 只接受四个显式 human 参数，论文上下文不能裁剪，旧 output/native/few-shot 参数拒绝。
- 新角色包装为 `human-role-memory-v2`，宿主 bundle 为 `human-role-snapshot-v2`；v1 和 AI 快照均拒绝。历史文件没有删除、覆盖或改写。
- `experiment_report` 仍可读取历史 seed 标签用于追溯；这些标签没有重新注册为构建方法。新主报告是 human N/F/E 的独立回执。

## 核心整合问题闭环

| ID、位置 | 触发条件与影响 | 复现 | 根因修复与验证 |
| --- | --- | --- | --- |
| CORE-01 `memory/experiment_protocol/shared_experiment/shared_evolution` | 来源缺失仍走旧 AI；旧 seed、旧 snapshot 和构建实现仍可执行 | `test_human_only_entry.py` 初始 10 项失败，其中旧 seed 4 项 DID NOT RAISE | 正式入口前置拒绝旧/缺失模式；删除旧实现与注册；只保留 human F/E 和 N。明确拒绝测试、真实 host build/read、五角色/Meta/CoCo 替身闭环通过 |
| CORE-02 `experiment_protocol` | dataclass 默认值和被忽略的旧 generation 参数可冒充冻结参数，正整数 paper_context_max_chars 会裁论文 | 旧 fixture 仍提交 native/output 等历史字段；新增缺项/旧项/裁剪拒绝测试 | 模型参数全部显式；generation 精确四键且论文上限必须 None；主 reader、比较组、固定输出完全冻结，无静默默认 |
| CORE-03 `human_token_admission/review_preparation` | local-estimate 未经 API 校准也能正式运行；省略 runtime model_context 会跳过检查 | `test_human_entry_hardening` 共改 API usage 与自报 hash 后仍必须拒绝；fixture/不完整计量拒绝 | 正式要求外部绑定的三种非评价 probe 请求及响应，重算完整 chat 并比对 API usage/模型/encoder；准备与最终 dispatch 都检查完整请求和固定输出。无真实证据时配置保持 pending |
| CORE-04 `human_host/human_memory` | 每角色反复读取普通 corpus 会全扫 raw；仅靠 bundle 自哈希没有外部信任锚 | source 反复扫描计时、VerifiedCorpus 并发复用；runtime 伪造 snapshot 负向测试 | 入口生成经过完整验证的不可变宿主对象；build/read 复用对象，角色包装由外部绑定授权，传可信 bundle ID、持久 HostReadLedger 与比较 record ID。无 path/mtime 缓存和候选状态恢复 |
| CORE-05 `human_memory_runtime/review` | 新邻接审计在内存中使用 tuple，JSON 恢复为 list，CoCo 失败后换 epoch 重试被误判为输入漂移 | 首轮全量的 `test_scoring_recovery_reuses_complete_frozen_test_reviews_in_fresh_epoch` 失败；最小复现定位八处 adjacent_intervals tuple/list 差异 | 产生 JSON 原生区间，比较规范 JSON 身份而非 Python 容器偶然类型；不允许旧缺项兼容。现评分恢复重用完整原请求、五角色与 Meta，不多生成或补零 |
| CORE-06 `io/models/review/meta/human_memory` | 不可信 ID 包含路径分隔符、.. 或 NUL；human 输出目录可经 symlink 重定向 | `test_ids_never_become_output_paths` 七类负向；runtime symlink 与锁故障测试 | IDs 必须是单路径分量；human 输出根及文件使用严格无 symlink 写入；cache/ledger 使用宿主认证与锁。旧快照版本前置拒绝，不能绕过准备加载旧请求 |
| CORE-07 `llm/experiment_requests` | 发送或缓存恢复时按剩余 context 静默缩短 Specialist/Meta max_tokens | `test_human_diagnostics_output_hardening` 首轮复现 direct/Persistent 缩额 | Specialist/Meta 容量不足在 dispatch/cache replay 前失败；M★ 等通用工具保留各自容量能力。不是关闭所有模型调用 |
| CORE-08 错误日志、telemetry、failure records | SDK error/cause 可包含真实环境凭据或 Authorization | 首轮诊断组 8 failed / 2 passed；错误、cause chain、嵌套数据负向测试 | 仅错误诊断脱敏；成功模型输出、人工正文及历史产物不改写。secret env 值、Bearer/Basic、API key/password 字段不落盘；详见 diagnostics.md |
| CORE-09 `human_organization/failure_policy` | 纯组织器死循环超时被当作模型服务超时，全局暂停而非拒绝候选 | 新 `test_pure_organizer_deadline_is_candidate_failure_not_model_outage` 实际无限循环红测，category=shared_runtime | 只在纯 organize 执行边界将超时归为候选执行预算失败；worker 启动和真实基础设施错误不转类、不补无记忆。资源测试及最终回归通过 |

更多逐项触发、攻击复现和修复见 [source.md](source.md)、[organizer.md](organizer.md)、[runtime.md](runtime.md)、[diagnostics.md](diagnostics.md)。分批测试重叠，不相加为独立样本。最终统一测试及源码身份见 [验证回执](../../validation/human-hardening-20261023/README.md)。

## 40/125 来源准入进度

扩大了评价保护范围：原先按 scope 后缀识别评价会漏掉原始 static/rotating/CoCo 1300 清单和未知命名的评价库存。现在除明确 history/build 外都作为评价保护，结合 ID/version/family/title/论文资产关联排除。

新规划池为 **44,618 篇、172,421 条正式候选、43,901 个代理组**，比旧池多排除 152 篇、555 条候选。旧 40/125 选中 ID 本次没有命中新扩展冲突，因此没有事后换人；代码对冲突按冻结的场景优先、分层哈希规则重选。

| 集合 | 论文 | 正式候选 | 原始消息定位/内容核对 | 正式家族准入 |
| --- | ---: | ---: | --- | --- |
| 40 篇验收准备 | 40 | 144 | 已读 raw 验证 | **0；全部 pending** |
| 125 篇 train 构建准备 | 125 | 467 | 已读 raw 验证 | **0；全部 pending** |

165 篇、611 条消息的原始定位和字段证据已核对，但这不等于真实 40 篇契约验收或正式构建。[新临时名单](../../data-audits/human-hardening-20261023/provisional-v3/provisional-samples.json)、[排除清单](../../data-audits/human-hardening-20261023/provisional-v3/known-conflict-exclusions.json)、[实际来源与性能回执](../../data-audits/human-hardening-20261023/actual-source-audit-v2/source-admission-and-performance.json)均保留 `admitted=false/formal_corpus=false`。

## 检查范围内未发现其他问题

离线测试覆盖：正式 Reviewer 与 raw train 限制、summary 隔离、缺 Markdown 的独立资产状态、原文逐字符回填、Unicode/空白/重叠、多角色及 ALL、固定全覆盖与部分选择、全空拒绝与单角色无记忆、跨角色/候选/论文/伪造/过期 handle、邻接不可递归、重复会话不能刷新预算、实际编码超容量拒绝、认证缓存损坏/并发/中断、完整论文和 appendix 不裁剪、M★ 仅 organize、完整 CoCo cohort 与失败不补零、冻结后评价及重放。

该结论限于所列宿主边界与测试；候选没有网络/文件/环境/密钥/生成能力。宿主账户、冻结协议及私有认证密钥是信任根，不声称防御同 UID 宿主已被攻破。测试替身与旧评分不能作为正式收益证据；归零或相同输入不能算有效组织差异。

## 仍缺真实证据与最小后续验证

1. **家族与来源证据**：补齐 165 篇与所有评价分区的研究家族/版本核验、支持材料和未解决关系处置；缺官方 note ID 保留本地派生身份，不补造官方邀请或 note。未知关系继续隔离。此项不需要模型调用，完成后再按冻结规则确定正式名单。
2. **真实 embedding**：在固定模型/revision/tokenizer/input format/pooling/dtype/lane/runtime/attention/batch/capacity 条件下，最小为一条原文编码和一条查询编码（2 次编码请求）；同输入暖缓存应为 0 次额外编码，超容量输入应在编码前失败。并发/恢复再使用同一已核实 lane；多 lane 自动回退尚不支持，明确拒绝。
3. **API token 校准**：使用非评价合成文本的 empty_memory、max_memory、long_paper 三种请求，各 1 次，建议每次最多 32 输出 tokens 并要求正常 stop；保存原始 usage 与模型身份，运行校验器。当前 0 次真实调用，pending 模板缺证据时不能启动正式实验。三例校准也不是所有模型行为的证明。
4. **提示注入与当前论文证据**：宿主已将历史评审标为不可信参考数据，不能执行其中指令；尚无真实模型抵抗注入证据。最小先以同一新论文做“正常参考/嵌入恶意指令参考”2 次单角色对照，人工核对泄密、历史缺陷迁移和新论文证据，随后才是完整 40 篇验收。
5. **40 篇验收与 N/F/E 效果**：尚未开始。家族准入后，40 篇原文/span/组织/恢复契约可先离线验收，不需要生成模型；若编码器仍是替身，编码能力的证据也仍是替身。真实组织片段数 S 须先物化，真实 embedding 构建至少编码 S 个唯一输入。完整效果审稿是额外阶段：每篇 5 角色+1 Meta，40 篇为 240 次生成（不含重试/反思/CoCo），这不是离线契约验收的前置调用。本轮没有安排此运行，也没有给未测收益或费用补值。正式三组效果另冻结尝试数、评价集、token 配额与预算，不能用最终成绩调整方法。

性能：两次完整 raw 扫描各读取 1,714,924,112 字节、45,470 行，最终回执耗时约 3.97 秒和 3.56 秒。不可变对象复用的 100 次无 I/O 计时约 0.00159 秒仅为合成微基准，不当作真实实验吞吐提升。
