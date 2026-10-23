# human 人工原文记忆：实施与离线验证

后续版本说明：本文件记录此前 `c7409f02` 的实现交付。当前已按新决定删除旧 AI 构建模式，并完成来源、组织沙箱、读取/缓存/恢复及预算硬化；当前规则和最终测试以[根因审计与修复回执](../audits/2026-10-23-human-hardening/README.md)为准。此前测试数字保留为历史检查点，不是本轮最终回归。

日期：2026-10-23。规范依据为[定稿方案](2026-10-23-human-review-memory.md)。本轮使用明确标记的测试原文、FakeEmbedding 和本地 tokenizer 验证代码；没有启动真实 embedding、M★ 搜索、正式审稿或 CoCo 实验。测试通过不代表真实模型验收或效果收益。

## 实现入口与边界

| 模块 | 已实现的职责 |
| --- | --- |
| `human_review_source.py` | raw train 来源和字段白名单；原始消息、原字段、资产状态与哈希；正式 family/admission 回执；测试来源显式 opt-in；corpus 绑定实际评价身份 |
| `human_organization.py`、`seeds/human_rule.py` | 单 Review 沙箱 organize；只允许修改 organize 的 AST；合法 span 宿主回填；固定规则全覆盖、部分选择、多角色/ALL、并集覆盖和去重统计 |
| `human_memory_runtime.py` | 宿主五角色 bundle；不可变向量缓存和容量审计；只读会话、可信 handle、命中邻接、累计预算；恢复只接收宿主产物 |
| `human_memory.py` | corpus → 沙箱组织 → 宿主 bundle → 独立角色包装；构建不接受生成客户端；新运行实例执行固定 plan_review，检索完全由宿主完成 |
| `memory.py`、`review_preparation.py` | human 专用检索分支；不执行候选 read/write/restore；空角色无记忆、无空模板；当前论文证据要求；完整请求与固定输出预算预检 |
| `experiment_protocol.py`、`shared_experiment.py` | human 来源接线；跳过 AI bootstrap；允许构建论文无 Markdown；固定主 reader；human 最终生成前物化全部论文 × 五角色配额 |
| `shared_evolution.py`、`mstar_prompts.py` | 新规则 seed 与独立无记忆组；human 不注册 experience_learner 或旧三 seed 的重复无记忆组；M★ 仅进化 organize，违规候选进入原修复流程 |
| `human_token_matching.py`、`human_comparison.py` | 独立、确定、有界的严格配平；记录原文与消息前后内容/哈希、实际 chat 差值、输出额度、归零原因、相同输入和配额分布；恢复时验证后回放 |
| `human_sampling.py`、`deployment/prepare_human_memory_samples.py` | 先冻结 40 篇场景要求再分层哈希；125 篇分层哈希；输出不可冒充正式 corpus 的临时名单和特征证据 |

源码位于 `AgentReview/agentreview/research_v2/`；沙箱 `organize` RPC 位于 `AgentReview/agentreview/reviewer_runtime/`。旧 AI 分支、三种旧 seed、历史配置及产物保留。工作开始时已有的未跟踪 `docs/plans/`、`docs/data-audits/` 内容未清理。

专用模板为 `AgentReview/configs/human_memory_experiment.pending.json`，保持 `status=pending`。正式加载器不提供测试来源开关；未经准入的临时名单无法作为正式实验 corpus 加载。

## 构建与读取

生产入口仍为共享实验 backend，使用 `memory_source.mode=human` 选择新分支。`_human_build()` 调用 `build_human_memory()`，不创建构建生成客户端，也不调用 `_bootstrap()`。原文仅由宿主从合法区间切出；候选只提交引用与路由。

每个候选重跑组织并产生自己的 program/plan/snapshot 绑定。五个角色包装引用宿主 bundle，读入时核对 corpus、候选、角色、tokenizer 和 embedding 身份；不恢复候选内部对象。组织执行与固定 plan_review 仍在沙箱中，人工原文库没有作为沙箱文件挂载或任意读取能力提供。

`HumanMemoryReader` 提供宿主只读 `query / expand_hit / select_entries / render`，审稿适配器将 `read()` 的已验证结果交给审稿上下文。最多一次 query、20 命中；邻接每侧 128 tokens、整次并集 512，最终块上限 2,048；实际 embedding 输入先审计 token 容量，超限报错。1,024 codepoint 只是固定规则初切边界。

主协议固定确定性 renderer、禁用检索后摘要；没有用 AI 改写原文或回写摘要。开启摘要需另冻结读取协议，不属于本轮主实验实现路径。

## 严格配平与恢复

最终只有 N、F_matched、E_matched 三组。E 冻结后，先为完整评价集全部论文 × 五角色准备原始读取和完整请求，再在相同空记忆 P0 上物化 F/E 的共同实际 chat token 差值。正文裁决只使用授权片段的原文前缀和合法 span；不填充，不改词。

裁决集合为预注册的有界原文 codepoint 前缀集合，`max_options=4096`；“最大配额”只指该有限集合的共同可达最大值，不宣称遍历全部字符串组合。完整 memory block 和 chat 差值分别检查 2,048 上限，审稿输出额度保持固定。无共同正配额则两边归零，保留论文及原因；相同最终输入另标记。

配额记录保存原始 read 和完整 messages、匹配后 read/messages、来源与快照身份。回放忽略随机会话 handle、缓存冷暖等易变诊断，严格核对稳定原文、候选版本、角色、查询、P0 与消息哈希。相同源码的不同候选版本分别绑定。恢复复用原有配额记录，不重写随机会话回执。每次审稿只携带当前论文/角色的一条记录。

向量缓存以实际 UTF-8 输入和完整计算身份为键。实际设备、dtype、tokenizer 与运行库身份须核实；未验证的 lane 或多 lane 自动回退不能复用缓存。每次编码审计和缓存命中单独记账，构建 accounting 与 snapshot 内容身份分开。`bundle.encoding-receipts/`、`build-invocations/` 保存不可变执行回执，latest 文件仅供定位；无可核账单时费用记 unknown。

## 离线验证与名单

[离线测试回执](../validation/human-memory-20261023/README.md)已保存：扩大回归 **221 passed、122 subtests passed**；最后 human 空库提示收紧后，定向复测 **117 passed、76 subtests passed**。两轮重叠，不相加为独立样本。覆盖原文、固定全覆盖、部分选择、多角色、空库、非法来源、越权 handle、邻接/预算、实际编码容量、精确缓存、恢复身份，以及旧 AI 模式回归。测试数据与编码器都标记为 offline fixture；没有真实模型回执。

[40/125 临时名单与抽样回执](../data-audits/openreview-20261023/human-memory-provisional-v1/README.md)已生成。40 篇有 144 条正式候选，125 篇有 467 条；已知代理家族互斥。40 篇包含缺完整 Markdown 13 篇、单字段 15 篇、多字段 25 篇，Unicode/长段/首尾空白/段分隔符场景均达到冻结最低要求。

名单状态为 `family_audit_pending`、`admitted=false`、`formal_corpus=false`。这些只是准备名单；没有导入正式 SourceCorpus，没有在这些真实评审上组织、编码或评测。

## 真实构建与实验前的剩余工作

- 完成临时样本与完整评价集的论文版本/研究家族核验，处理全部未解决关联，再产生正式 family 回执、40/125 名单和 corpus。导出来源说明及原始 note 身份证据仍需补齐。
- 冻结正式模型/embedding/tokenizer、实际计算 lane、运行库、编码容量及可核费用身份，验证真实 embedding 服务兼容性；本轮仅验证测试编码器及适配器契约。
- 完善 pending 配置的资产/分区/S2/评价清单、搜索次数、随机种子、固定输出和费用预算；本轮没有生成可运行的正式实验配置。
- 核对本地 chat token 估计与真实服务端 usage，完成正式 40 篇离线契约验收以及真实构建回执，随后才可开展授权的 N/F/E 真实评审、Meta、CoCo。
- 目前正式 corpus 校验会重复完整扫描 raw train。后续可用宿主持有的、首次完整字节验证后的不可变会话对象减少重复 I/O；本轮保留严格慢路径，没有以 stat 缓存跳过准入校验。

历史实验回执、测试替身分数和静态检查均不替代上述真实模型、数据准入与效果证据。
