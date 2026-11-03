# AgentReview 1030：当前源码架构与人工审查指南

审计日期：2026-11-03（Asia/Shanghai）。审计对象为 `/data/xyj/shengao/AgentReview_1030`，分支 `1030`，本次清理前提交 `4e878a68176738161489eddc9279e49cb31ad24b`。本文描述该提交加本次工作区更新后的实现；提交号本身不包含尚未提交的清理修改。

本目录是 `AgentReview_0930` Git 仓库的 linked worktree：代码和实验文件有独立工作目录，但 Git 对象和部分 refs 共用。不能把它描述为独立 `.git` 仓库，也不要通过删除 `.git` 文件或操作共同 Git 目录来清理程序。

本文依据当前 Python 源码与配置编写。配置中的模型、端口、容量和历史 identity 是声明或历史观察，不代表审计时服务在线。离线测试、来源哈希检查和历史分数，也各自不等于当前源码的真实模型全链路验收。具体清理范围、验证结果与归档位置见 [本次清理说明](CLEANUP_1030_20261103.md)。

## 1. 系统现在做什么

AgentReview 1030 使用已有人工评审原文构建记忆，通过五个固定 Specialist Reviewer 审阅论文，再由 Meta 生成完整 Final Review。官方 CoCo 的 Split → Classify → Judge 评估 Final Review；开发集上的 `Paper.` 分数用于共享记忆组织程序的离线演化。

当前正式实验强制 `memory_source.mode = human`。初始策略只有 `human-rule-field-paragraph-v1`；候选只可修改 `KnowledgeBase.organize(self, source)`。原文内容、读取算法、Query/schema、角色职责和审稿指令均不参与演化。所谓“共享记忆程序”是五角色共用一份程序版本；角色快照、检索结果、模型客户端和可变执行状态保持各自身份，不是五角色共写一个在线知识库。

核心证据：[APISharedBackend](../AgentReview/agentreview/research_v2/shared_experiment.py)、[SharedEvolution](../AgentReview/agentreview/research_v2/shared_evolution.py)、[organize-only 校验](../AgentReview/agentreview/research_v2/human_organization.py)、[初始程序](../AgentReview/agentreview/research_v2/seeds/human_rule.py)。

```mermaid
flowchart TB
    RAW[获准人工评审原始导出与家族证据] --> V[VerifiedCorpus：原文、来源、分区核验]
    V --> O[共享候选 KnowledgeBase.organize]
    O --> SP[SpanPlan：只返回原文字段与半开区间]
    SP --> H[宿主提取原文 + 固定编码 + 五角色快照]
    PAPER[冻结论文 / 当前分区] --> Q[固定 title + abstract Query]
    H --> READ[宿主固定 reader / 累计读取账本]
    Q --> READ
    READ --> R[QUAL / CLAR / SIGN / ORIG / POL]
    PAPER --> R
    R --> META[固定 Meta / 完整 Final Review]
    PAPER --> META
    META --> SPLIT[官方 CoCo Split]
    SPLIT --> CLASSIFY[官方 CoCo Classify]
    CLASSIFY --> JUDGE[显式替换的 DeepSeek Judge]
    JUDGE --> RECEIPT[完整逐篇回执 / Paper.]
    RECEIPT --> SELECT[开发集父代选择 / Champion]
    SELECT --> REFLECT[M★ 反思 + 有限候选修复]
    REFLECT --> O
    SELECT --> FREEZE[所有三个搜索均冻结]
    FREEZE --> FINAL[最终 N / F_matched / E_matched 配对评价]
```

## 2. 目录地图与阅读入口

| 路径 | 当前职责 | 人工检查重点 |
|---|---|---|
| `AgentReview/agentreview/research_v2/` | 实验协议、人工记忆、审稿、CoCo、共享演化和持久记录 | 当前主实现，按下文调用链阅读 |
| `AgentReview/agentreview/reviewer_runtime/` | 候选进程、bubblewrap 沙箱、宿主工具和计算预算 | 候选能够访问什么、超限如何归因 |
| `AgentReview/agentreview/reviewer_identity.py` | 冻结五角色与 Meta 身份 | 提示文件哈希、固定角色顺序、输出契约 |
| `AgentReview/REVIEW_Request.md` | 五个 Specialist 的职责与要求 | 修改会改变冻结生成身份 |
| `AgentReview/META_SYNTHESIS_Request_v2.md` | Meta 的独立结构化生成契约 | 观点/建议边界、引用与确定性渲染 |
| `AgentReview/memory_evolution/` | 保留的编码适配等底层实现 | 不应因名称较旧就认定未使用 |
| `deployment/` | 数据准备、校准、运行、监控、报告和服务运维入口 | 区分当前 1030 入口与兼容工具 |
| `deployment/remote_1030/` | 固定单 lane embedding 与远端 CoCo 控制 | 明确分配、loopback、SSH、进程身份 |
| `config/1030-human-smallflow/` | 当前 study、模型模板、embedding identity | pending 模板、用户 local 配置和历史部署事实的区别 |
| `data/` | 冻结论文、评审来源、分区和必要来源证明 | 属于输入，不能按“旧结果”一概清除 |
| `AgentReview/tests/` | 离线回归、契约和入口测试 | fixture 证明契约，不能代替真实评分 |
| `docs/` | 当前人工审查文档，以及仍被数据哈希绑定的273个来源证据文件 | 保留的 data-audits/validation 是输入闭包，不可按旧日期直接删 |
| `artifacts/` | 新运行产物及当前输入必须引用的少量校准文件 | 历史运行主体归档，保留的14个文件属于闭包依赖；默认忽略 |

依赖文件为 [requirements-runtime.txt](../AgentReview/requirements-runtime.txt)、[requirements-coco-original.txt](../deployment/requirements-coco-original.txt)；仓库通过 `PYTHONPATH=AgentReview:deployment` 使用源码包，不是依赖一个 `pyproject.toml` 安装后的应用。

本次将可移走的历史内容整理至仓库外兄弟目录 `AgentReview_1030_archive/cleanup-20261103-<时间戳>/`，归档保留相对路径和逐文件 SHA256；压缩清单位于 `docs/cleanup-20261103/archive-manifest.jsonl.gz`。必须参与现有输入哈希验证的旧日期文件仍保留原位置、原字节，因此看到少量旧日期证据不表示清理遗漏。7个历史一次性部署/发布脚本也随归档保存；当前所有程序入口以工作区保留文件为准。

## 3. 入口与配置的层次

### 3.1 当前整组 1030 入口

[run_human_smallflow_1030.py](../deployment/run_human_smallflow_1030.py) 提供 `prepare / freeze / run / status`，默认 study 为 [study.pending.json](../config/1030-human-smallflow/study.pending.json)。

| 动作 | 读取与写入 | 能证明什么 |
|---|---|---|
| `prepare` | 读取本地数据 receipt，生成三个 pending protocol 和 readiness | 本地输入闭包/模板准备；不发生成请求，不是正式冻结 |
| `freeze` | 核验显式预算、真实 token admission、远端编码身份、CoCo 源码/模型/环境/SSH；生成 scoring、三份 protocol 和 study freeze | 通过所执行的冻结检查；返回 `formal_started: false` |
| `run` | 只接受完整且身份一致的 frozen study；持 study 锁；启动预算账本；依次运行三个开发搜索，全部冻结后再运行三个最终评价 | 运行状态仍需看逐阶段回执，不能只看 PID |
| `status` | 读取配置和已有 study/search/final 状态 | 文件状态摘要，不能单独证明模型或评分正确 |

从仓库根运行的只读帮助入口：

```bash
/data/xyj/envs/coco-original/bin/python -B deployment/run_human_smallflow_1030.py --help
/data/xyj/envs/coco-original/bin/python -B deployment/run_human_smallflow_1030.py status \
  --study config/1030-human-smallflow/study.pending.json
```

`run` 的 `--study` 必须显式指向新生成且通过验证的 `study.frozen.json`；pending 文件不能直接启动正式实验。真实 API 校准、freeze 和 run 都有外部依赖，不属于无网络离线自检。

### 3.2 底层共享实验入口

[research_v2/cli.py](../AgentReview/agentreview/research_v2/cli.py) 通过 `python -m agentreview.research_v2` 提供：

- `shared-experiment --protocol ... --output ... --action preflight|run|final-test`；最终测试还要求 `--frozen-system`，故障恢复可传 `--repair-evidence`。
- `experiment-report --manifest ... --output ... --report-stage development|final`，仅从已有材料派生报告。

底层入口不是绕过 study 规则的后门。protocol 包含 study freeze 绑定时，最终测试同样经过 `validate_study_freeze()`。旧日期命名的 pilot/smallflow 工具保留兼容、准备或报告用途，不因此使旧 AI 构建模式重新获得正式准入。

### 3.3 四层配置身份

1. **ModelConfig 默认值**：库的后备参数，见 [config.py](../AgentReview/agentreview/research_v2/config.py)。不是现场服务观察。
2. **pending/template**：声明实验意图，允许占位符；不能作为已验收配置。1030 模型模板要求显式 API URL，`response_model` 为 `deepseek-v4-1-flash-261017`，而库默认仍为 `260910`；以实际冻结配置为准。
3. **用户 `*.local.json` 与 `.env`**：机器相关参数和凭据变量来源；由 `.gitignore` 排除。不要把 API key 写进配置、文档或发布包。
4. **frozen artifacts**：绑定输入、模型、源码、输出预算与运行身份。`runtime_identity()` 收集运行源码；`generation_identity()` 使用 `api-backend-generation-dependency-closure-v1`，从 `assess` 的生成区段、构造函数和最终配对入口，递归收集通过 `self` 引用的方法、直接名称引用的同模块函数/类及其 import 绑定，并保护类声明。`bound()` 的输入 SHA 校验、输出预算、快照授权等辅助逻辑因此也受保护；生成源码和角色/Meta 身份一起参与绑定。身份元数据函数自身单独处理，不沿它们展开整个评分运行身份。未来新增生成入口或动态分派仍需显式更新该契约和回归。路径/字节或生成逻辑变化需要新身份，不能靠手改旧 SHA256 伪装原实验恢复。

## 4. 当前 1030 小流程的实验契约

该小流程在 `load_study()`、`data_inputs()`、`make_protocol()` 中固定以下条件。这些数值属于此 study，不是所有底层模块的通用默认值。

| 项目 | 当前 study 规则 |
|---|---|
| 来源 | 125 篇 build 论文、470 条人工评审 |
| 开发与最终集合 | static=5、rotating=10、sealed_test=20 |
| 搜索重复 | Search Random Seed 为 `0 / 1000 / 2000`，按序运行 |
| 变异预算 | 每个搜索尝试 3 个新候选；失败同样消费尝试身份 |
| 初始 Memory Seed | 一个：`human-rule-field-paragraph-v1`；不要与三个随机 seed 混淆 |
| 审稿与汇总 | 五角色；`final_mode=meta` |
| S2 | 所有 arm 强制 off；不补造缺失的历史抓取 |
| 反思案例 | 每轮新评完整 rotating，选择最低 `Paper.` 的 1 篇详细案例；同分用独立随机流 |
| 失败预算 | candidate repair=1，round repair=0，candidate failures=3，逻辑请求 attempts=2 |
| 论文输出预算 | specialist=4096、meta=8192；reflection 与运行总预算必须显式填写 |
| 最终开启条件 | 三个搜索的系统全部冻结，才能打开任何最终测试论文/参考资产 |
| 结论范围 | 小规模、已有集合、历史暴露有标记的诊断；不据此宣称统计显著或严格未见测试 |

数据分区和历史暴露的身份由 [experiment_protocol.py](../AgentReview/agentreview/research_v2/experiment_protocol.py) 校验。build 供来源记忆，static 供选优，rotating 供反思，sealed_test 供冻结后的配对评价；最后一类反馈不能用于回调开发或选择随机 seed。

## 5. 数据准备与人工原文信任链

### 5.1 输入闭包

[prepare_human_1030_inputs.py](../deployment/prepare_human_1030_inputs.py) 的 `LocalClosure` 从已有准入配置递归迁移 JSON 依赖，先核原始 digest，再自底向上重绑路径和内容身份。论文正文和评分 JSONL 作为不解释的原始字节校验；若证据绑定历史脚本字节，按 Git 中精确匹配的 blob 保存为 `historical-bytes` 数据，不执行旧代码。

脚本核验 `125/470/5/10/20` 清单、分区身份/研究家族/内容键不重叠、source ID 顺序与原始消息保持不变。它不会重新做学术家族判断，也不会调用生成、embedding 或 CoCo。raw OpenReview export 是明确共享的外部信任根，外部模型、环境和数据来源应在 inventory 中区别记录。

[normalize_human_1030_build_metadata.py](../deployment/normalize_human_1030_build_metadata.py) 是现有来源元数据规范化工具；其结果是新的派生输入身份，不能把它描述为重新采样或新完成的效果实验。

### 5.2 来源准入

[human_review_source.py](../AgentReview/agentreview/research_v2/human_review_source.py) 负责字段抽取、原始 message 身份、来源哈希、家族证据、评价集合身份与 corpus 验证。正式 `load_verified_corpus()` 返回 `VerifiedCorpus`，附完整核验报告；测试数据须显式 `allow_offline_fixture`，不能直接进入正式 host。

`source_id` 标识原始人工评审，`source_sha256` 标识含来源关系的对象，`field_sha256` 标识原文中的字段内容。组织计划仅引用这些已批准字段，不能通过候选自报“可信原文”注入新正文。

## 6. 可演化程序与宿主边界

[human_rule.py](../AgentReview/agentreview/research_v2/seeds/human_rule.py) 定义固定 `KnowledgeItem`、`Query`、指令、`plan_review()` 与 `KnowledgeBase`。基线按字段/段落边界初次以 1024 字符切片，再合并纯空白片段以保留全部原文；只依据完整字段名或独立标题行路由角色，无法明确匹配的内容路由 `ALL`。

候选唯一可变位置是 `KnowledgeBase.organize(self, source)` 的函数体。`validate_organize_only_candidate()` 删除该函数体后比较完整 AST，所以 imports、helper、schema、指令、reader 或 `plan_review()` 的变化都会被拒绝；同时有源文件/AST 大小与允许规则语言检查。

`organize` 返回以下描述符，不返回候选拼写的记忆正文：

```text
source_id, field, start, end, target_roles, group, order
```

坐标为 Python 字符串半开区间 `[start,end)`。`validate_spans()` 核坐标、字段、角色、metadata token、重复路由，再由宿主执行 `source.fields[field][start:end]`，产生 exact text、哈希和 item ID。`coverage_report()` 与 `require_nonempty_memory()` 拒绝五角色全部为空的候选；固定基线还必须覆盖全部获准来源字符。候选不要求每个角色均非空，覆盖与角色分配均记录；这些是来源组织属性，不是审稿质量指标。

候选经 [sandbox.py](../AgentReview/agentreview/reviewer_runtime/sandbox.py) 的独立进程执行。正式路径要求可用 bubblewrap；限制文件可见性、网络能力、工具调用和计算资源。程序通过透明宿主接口交换可序列化数据，不直接获得原始 corpus 文件系统或 CoCo 评分路径。AST 检查与进程隔离各有作用，不能只保留其中一层就宣称等价。

## 7. 记忆构建、编码、读取与打开中的账本

### 7.1 构建

[build_human_memory()](../AgentReview/agentreview/research_v2/human_memory.py) 每次重新执行 organize；仅缓存输入完全相同且计算身份一致的向量，不把旧组织结果当新候选构建。一次构建生成共享不可变 `bundle.json`、五份角色快照、encoding receipt 和 build receipt；角色通过 `target_roles` 获得各自可检索条目。

build 不调用 LLM，`generative_body_requests=0`。人类原文不会在构建期被总结、重写或自动生成“经验”；反思 LLM 用于改 organize 程序，属于另一个离线阶段。

无记忆组也生成显式快照身份，但 bundle 为空；它保留相同角色、非记忆审稿策略、Meta 与 S2 条件，只关闭历史记忆检索/注入。

### 7.2 固定单 lane 编码

1030 整组入口选择 [RemoteSingleLaneEmbedding](../AgentReview/agentreview/research_v2/embedding_single_lane.py)，外包 [VerifiedHumanEmbeddingAdapter](../AgentReview/agentreview/research_v2/human_memory_runtime.py)。构造时验证 `/identity` 与 `/health`，后续 `/audit`、`/encode` 逐次验证 provider fingerprint 和 human compute identity。

当前配置记录的是 Qwen3-Embedding-8B 固定 revision `1d8ad4ca9b3dd8059ad90a75d4983776a23d44af`、FP32、SDPA、batch=1、last-token pooling、L2 归一、4096 维。1843 token 是所记录部署 lane 的容量，输入超限直接拒绝，不能截断、换 lane 或回退本机 CPU。

旧 [embedding_remote.py](../AgentReview/agentreview/research_v2/embedding_remote.py) 仍提供不同协议的远程 FP32/CPU 兼容适配。它的存在不表示 1030 单 lane 自动拥有 CPU fallback；provider、计算身份、截断契约必须分别审查。

### 7.3 固定读取

`HumanMemoryReader` 位于 [human_memory_runtime.py](../AgentReview/agentreview/research_v2/human_memory_runtime.py)：

1. 按论文标题/摘要与角色构造固定 Query，不让候选改查询或反复试读。
2. 每次 invocation 只查一次；在该角色可见的 items 上算 cosine，按分数降序、item ID 稳定消歧，最多 top-20。
3. 命中只能在同一 source/field 内扩展；前后各最多 128 token，累计相邻原文最多 512 token。
4. 宿主合并重叠片段，累计工具返回与最终记忆块均受 2048 token 限制；超限保留预算拒绝证据。
5. 返回实际原文区间、哈希、命中、扩展、空结果原因和编码成本。`summary_enabled=false`。

对 BPE token 非单调边界，源码采用有界的逐边界实际计数，不能用字符估算、二分或首个超限即停止替换而声称协议不变。

### 7.4 `human-read-ledger` 是什么

[human_host.py](../AgentReview/agentreview/research_v2/human_host.py) 创建只存在于宿主进程内的 `HumanHostContext`，持有 verified corpus、授权快照与 `HostReadLedger`。生产 reader 必须取得宿主授权，不能仅靠一个自洽的 JSON 快照恢复。

`HostReadLedger` 在 `<run_root>/human-read-ledger/` 保存按读取 scope 派生的哈希文件名。scope 绑定快照、角色、当前论文、reader 和计算身份，排除随机 session ID；读取先 claim、完成后持久化结果，恢复可重放原结果，防止重启 session 重新获得读预算。底层 `_HostAuthenticatedStore` 使用宿主认证、文件锁与原子写入保护记录。

IDE 打开的 `.../runs/seed-0/search/human-read-ledger/adbceb...json` 正属于这一层。它是恢复/读取证据，不是原始人工评审，也不是 CoCo 分数。清理时若归档整个旧 run，必须将其连同宿主配套文件一起保留；单独复制一个 JSON 不足以证明可恢复。

## 8. 五角色与 Meta 的生成链路

无 execution profile 时，`APISharedBackend.assess()` 顺序执行论文及五角色，共用该 assessment 的持久请求 client。启用 execution profile 的论文生成调用 `_generate_paper()`，按 `role_workers` 并发，每角色有独立 CompletionClient、请求目录、Toolkit 和 Sandbox，并始终按 `QUAL / CLAR / SIGN / ORIG / POL` 固定顺序收齐输出。并发路径共享不可变输入和编码接口，不共享可变 completion metadata。

[review_preparation.py](../AgentReview/agentreview/research_v2/review_preparation.py) 冻结完整 messages 与检索 provenance；[review.py](../AgentReview/agentreview/research_v2/review.py) 保存 request、原始响应、生成身份和 Specialist Review。当前正文经 [paper_context.py](../AgentReview/agentreview/paper_context.py) 生成；超容量与固定输出预算不应通过静默缩短原论文解决。

[reviewer_identity.py](../AgentReview/agentreview/reviewer_identity.py) 校验五角色/Meta prompt 文件 SHA256。Meta 不是第六个可演化 Specialist，它从冻结论文和有序 Five-Review Bundle 生成结构化观点、证据、建议与 recommendation。[meta.py](../AgentReview/agentreview/research_v2/meta.py) 校验输出字段和引用身份，再确定性渲染完整 Final Review。

底层支持 `concat` 消融：用固定角色标题拼接相同五份完整评审；1030 主入口固定选择 `meta`。Meta 失败不能静默切 concat 并保留原实验身份。

## 9. 请求持久化、token 与预算

[OpenAICompletionClient](../AgentReview/agentreview/research_v2/llm.py) 使用显式 `ModelConfig` 和 `ARK_API_KEY`，通过 Chat Completions 流式收集完整响应；SDK `max_retries=0`，由宿主拥有重试预算。验收要求返回 model 与配置的 `response_model` 完全一致、唯一 choice、`finish_reason=stop` 且正文非空。只收到部分流不是完整成功。

[PersistentCompletionClient](../AgentReview/agentreview/research_v2/experiment_requests.py) 在发请求前持久化 attempt reserved，保存完整成功/错误和请求哈希；相同完整请求可复用核验成功响应。保留 reservation 却无确定返回的中断不视作“未发送”，不会自动清零重发。仅 transient 错误能消费后续有限重试；确定性错误直接失败。

[token_accounting.py](../AgentReview/agentreview/research_v2/token_accounting.py) 与受许可保存的 DeepSeek tokenizer 提供本地 token 计数，[human_token_admission.py](../AgentReview/agentreview/research_v2/human_token_admission.py) 核验真实校准与模型绑定。Specialist/Meta 保留完整输入和冻结输出额度，放不下就拒绝；反思使用独立显式额度与 [reflection_budget.py](../AgentReview/agentreview/research_v2/reflection_budget.py) 的材料打包规则。

[runtime_limits.py](../AgentReview/agentreview/research_v2/runtime_limits.py)、[transport_observer.py](../AgentReview/agentreview/research_v2/transport_observer.py) 记录实际 cloud/local HTTP 尝试与总墙钟预算。`call-budget.json` 在真实 run 才启动计时，恢复保留使用量和 deadline；单请求 deadline 包括排队、连接与读取。并发槽限制另由 [request_admission.py](../AgentReview/agentreview/research_v2/request_admission.py) 的跨进程文件锁实现，不能将请求额度和并发额度混为一谈。

## 10. CoCo 的调用、计分与完整性

### 10.1 官方实现保持不变

[development_coco.py](../AgentReview/agentreview/research_v2/development_coco.py) 冻结独立 CoCo checkout 的源文件、Split/Classify 模型树、Python 环境、BERTScore 模型与 tokenizer/cache 身份。官方 prompts、解析、缺失尾段恢复、classification、fallback 和评分算法保持原行为。

生产 worker 使用：

```text
<frozen python> -s -B -m agentreview.research_v2.development_coco_worker
  --request <json> --stage split|classify|judge --output <json>
```

父进程设置 PYTHONPATH 并在隔离 stage 目录运行，避免把模块入口与直接文件执行混淆。worker 动态导入冻结 CoCo modules，只做 API、部署、容量、审计与显示名映射等适配。

Split/Classify 使用作者专用权重与独立服务；Judge 从原 GPT-5-Mini 显式替换成配置的 DeepSeek，high reasoning。此身份应报告为“CoCo 指标 + DeepSeek Judge”，不能直接当作原论文原 Judge 分数。

### 10.2 回执准入

Final Review 经 `evaluate_final_reviews()` 进入 Split → Classify → Judge。每阶段保留原始输出、transport/integrity 证据，之后生成逐篇与聚合 receipt。`normalize_table()` 仅映射显示字段，不能改变数值或分母。

`validate_assessment_receipt()` 要求原定全部论文都有有限且适用的 `Paper.` 分数、准确计数、当前 epoch、准确 review/candidate/snapshot/model/scoring/provenance。失败不补零，不用成功子集均值选优。多篇/多 worker 结果由 [cohort_receipt.py](../AgentReview/agentreview/research_v2/cohort_receipt.py) 合成并再次检查完整集合。

主指标是完整 Final Review 的标准 `Paper.`，不是五角色内评分均值，也不是 memory coverage 或服务吞吐。CoCo 官方允许的缺段恢复不能被新增宿主 raw-coverage 门槛反向否定。

## 11. 共享演化、失败与恢复

[SharedEvolution.run()](../AgentReview/agentreview/research_v2/shared_evolution.py) 先持久化初始 F 和 N 比较身份，再评价并将完整 F 纳入共享候选池。每个新 attempt 的流程为：

```mermaid
flowchart LR
    P[当前完整候选池] --> S[static Paper. softmax 选父代]
    S --> R[持久化 rotating 抽样与 RNG 状态]
    R --> E[新评父代完整 rotating]
    E --> C[低分开发案例与轨迹]
    C --> M[M★ high reasoning 产生程序差异]
    M --> V[organize-only 校验 / 有限修复]
    V --> A[候选 static 全量评分]
    A --> G[完整 receipt 准入]
    G --> P
    G --> F[冻结当前 Champion]
```

`select_parent()` 对全部合格候选按同一 static `Paper.` 做稳定 softmax，温度严格为正；Champion 取可比完整候选中的最高分。parent、rotating、reflection 使用分离并持久化的随机流，恢复不重新开始抽样。

`APISharedBackend.propose()` 保存完整开发 feedback，同时为反思只打包允许的开发案例与 provenance；[MstarReflection](../AgentReview/agentreview/research_v2/mstar_adapter.py) 产生 patch/Python、保存 diff 和校验轨迹。human 正式调用显式 `max_fix_attempts=0`，候选的那一次修复由外层 failure controller 统一消费，不能因该类通用默认值为 3 就报告“内部还有三次免费修复”。

[failure_policy.py](../AgentReview/agentreview/research_v2/failure_policy.py) 区分候选契约错误、单篇生成/评分错误和共享运行故障。确认为候选违规才进入候选修复/失败计数；服务或评测归因未明不能变成低分候选。共享问题暂停比较，修复 evidence 明确记录 cause、repair、validation，再开启新 Evaluation Epoch、统一重评受影响组。

`search.json`、`failure-policy.json`、`recovery/eN/commit.json` 和相关原子记录共同支持恢复。上一版 Champion 可保留身份，不能让尚未完整重评的结果替换 winner。预算终止时只有经过完整比较校验才可冻结 terminal Champion；“ended”与“complete”要结合 winner/政策身份判断。

## 12. 最终 N / F / E 比较

`run_shared_final_test()` 先验证 frozen system、promotion policy、generation identity 和“三个搜索均冻结”的 manifest，再打开 sealed assets。三个最终 arm 为：

| arm | 含义 |
|---|---|
| N | 与相同 AgentReview 审稿策略匹配的无历史记忆对照 |
| F_matched | 固定初始人工原文组织策略，匹配实际记忆暴露额度 |
| E_matched | 开发选出的冻结 Champion，匹配相同实际暴露额度 |

[human_comparison.py](../AgentReview/agentreview/research_v2/human_comparison.py) 在正式生成之前，为每篇论文×五角色冻结 F/E 的完整 prompt 配对。[human_token_matching.py](../AgentReview/agentreview/research_v2/human_token_matching.py) 只从宿主已得到的原文片段有界前缀中选择，计算实际完整 chat 相对空记忆 baseline 的 token 增量，取双方合法增量交集的最大值 `t ≤ 2048`。

它不会补字、重复原文、另发生成请求或使用近似 token 匹配。如果没有共同非零额度，`t=0`，论文仍保留原集合；必须报告零暴露比例、完全相同 prompt 比例、有效非零且不同输入的 pair 数，不能将“完成配对准备”写成“已证明演化有效”。固定策略与 Champion 相同也允许完整记录，不能为制造不同而重选 winner。

## 13. 并发与可选 v3 执行层

没有 execution profile 时，`assess()` 走顺序批式编排：构建快照、逐篇顺序生成全部角色和 Final Review、提交完整 manifest，再评分；该路径不使用并行角色 helper。

配置 `execution_profile` 后，`APISharedBackend` 校验绑定文件并启用对应路径：旧 profile 为按论文完整生成+评分的 coupled worker；`shared-api-execution-v3` 使用 [PaperPipeline](../AgentReview/agentreview/research_v2/paper_pipeline.py) 的有界持久 handoff，将 review workers 与 score workers 分开。

v3 ticket 绑定候选、快照、五角色原始输入顺序、生成身份、review manifest；重启先验 ticket 和 result，不能只看“ready/scored”标记。ready capacity 提供背压，跨进程 endpoint 槽限制总请求数。1030 `make_protocol()` 本身没有自动注入 execution profile；旧目录中存在 v3 配置不表示当前 study 默认启用了它。

## 14. 部署、状态、报告与运行产物

### 14.1 服务边界

- 生成与 Judge：显式 Ark Chat Completions URL，API key 从环境读取；响应模型必须与冻结 literal 一致。
- Embedding：[remote_1030/embedding_service.py](../deployment/remote_1030/embedding_service.py) 提供 `/identity /health /audit /encode`；绑定实际模型文件、代码、运行依赖、GPU UUID、分片和容量。FP32 CPU 初始加载不表示 CPU 编码 fallback。
- CoCo Split/Classify：[remote_1030/coco_control.py](../deployment/remote_1030/coco_control.py) 在明确配置、显存与身份检查后复用 [coco_services.py](../deployment/coco_services.py)；控制精确匹配的 PID/UID/start time/command。
- 隧道：[start_1030_coco_tunnels.py](../deployment/start_1030_coco_tunnels.py) 管理显式 SSH 转发；远端服务保持 loopback。实际可用端口、GPU 和服务身份必须现场核验。

远端 `.pending.json` 和 `.service.in` 是部署模板；`embedding.identity.json` 是某次观察的完整身份，不是永远在线的承诺。主机上的模型权重、Python 环境、官方 CoCo checkout、BERTScore/HF 资产及 raw OpenReview 导出是显式外部依赖，不能描述为完全离线且无需宿主资产的自包含仓库。

### 14.2 主要运行文件

下表是新运行的逻辑布局；历史目录的物理归档路径以清理说明为准。

| 路径（相对 study output root） | 作用 |
|---|---|
| `pending/seed-*.protocol.pending.json` | 待冻结的每搜索配置 |
| `frozen/scoring.frozen.json`、`frozen/seed-*.protocol.frozen.json`、`study.frozen.json` | 明确的评分、搜索与整组冻结身份 |
| `study-state.json`、`study.lock`、`call-budget.json` | 整组阶段、并发启动锁与预算账本 |
| `runs/seed-S/search/search.json` | 候选池、谱系、attempt、champion/winner |
| `runs/seed-S/search/failure-policy.json` | 有限预算、暂停/重评状态、epoch |
| `.../search/programs/`、`proposals/`、`memory/` | 程序、反思/差异/校验、快照与构建回执 |
| `.../search/human-read-ledger/` | 宿主累计读取与重放证据 |
| `.../search/assessments/eN/` | recipe、角色/Final Review、请求、CoCo 原子/合成回执 |
| `.../search/winner.json` | 经完整比较冻结的系统 |
| `all-searches-frozen.json` | 三个独立搜索全部冻结的最终开启门槛 |
| `runs/seed-S/final/human-matched-quotas*.json` | 生成前冻结的实际 token 配对证据 |
| `runs/seed-S/final/final-test.json` | 最终三个 arm 的状态和评分引用 |
| `monitoring/latest.json`、`monitoring/进度与结果.md` | 可重建的派生监控输出 |

[monitor_human_smallflow_1030.py](../deployment/monitor_human_smallflow_1030.py) 是读记录的 watcher，核 PID UID/start ticks、freeze 与逐篇评分完整性，不能发实验请求；仅写 monitoring 派生文件。`--once` 适合单次查看。[experiment_report.py](../AgentReview/agentreview/research_v2/experiment_report.py)、[evolution_round_report.py](../deployment/evolution_round_report.py)、[paired_benchmark_report.py](../deployment/paired_benchmark_report.py) 等从已有原始资料生成报告，不是评分器。

## 15. 人工全面审查的建议顺序与验收边界

| 顺序 | 阅读与核对 | 核心问题 |
|---|---|---|
| 1 | study → `run_human_smallflow_1030.py` → `experiment_protocol.py` | 当前运行的究竟是哪份配置，分区/预算/历史暴露是否明确？ |
| 2 | data receipt → corpus → `human_review_source.py` | 人工原文是否真实可追溯，所有 family/来源绑定是否仍可验证？ |
| 3 | seed → `human_organization.py` → sandbox | 演化是否严格只改 organize，候选是否能越过宿主？ |
| 4 | `human_memory.py` → `human_memory_runtime.py` → `human_host.py` | 原文、角色、向量、token 和读取账本是否守恒？ |
| 5 | `review_preparation.py` → `review.py` → `meta.py` | 非记忆条件、五角色顺序、完整输入输出是否保持？ |
| 6 | `llm.py` → `experiment_requests.py` → runtime/admission | 实际模型 literal、重试、缓存和预算是否闭合？ |
| 7 | `development_coco.py` → worker → 官方 checkout | 是否保留官方语义，回执是否绑定完整集合和真实分母？ |
| 8 | `shared_evolution.py` → `failure_policy.py` → reflection | 父代/选优是否只看开发全量结果，恢复是否保存 RNG/attempt？ |
| 9 | `human_comparison.py` → matching → final-test | 是否三搜索先冻结、F/E 真正匹配并报告 t=0？ |
| 10 | 当前测试、清理说明与必要真实验收 | 所报告的证据究竟属于源码、fixture、服务观察还是当前真实实验？ |

离线主测试命令为：

```bash
PYTHONPATH=AgentReview:deployment \
  /data/xyj/envs/coco-original/bin/python -B -m pytest -q AgentReview/tests
```

固定 tokenizer/字面标记回归现在使用独立 fixture，避免删除历史运行记录后整组检查被 skip；fixture 只覆盖协议边界，不伪装真实请求或真实效果证据。

本次实际测试命令和结果以清理说明为准。对环境相关失败，要区分缺依赖、隔离工具不可用、fixture 过期与产品错误；不能为了让测试变绿删除真实约束或改官方 CoCo 语义。

源码能确认接口、失败路径、身份和持久化设计；离线回归能确认其覆盖场景。它们不能单独证明远端当前可用、真实模型稳定、每种崩溃均已故障注入、实验已完成或记忆带来收益。当前程序有改动后，旧 frozen study/winner 绑定的源码身份通常不再匹配，应归档原身份并为新运行重新冻结；不能直接复用旧赢家或把旧分数标成当前清理后代码的结果。
