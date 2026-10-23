# AgentReview 0930 当前架构与验证边界

2026-10-23 后续准入与预检：见[最新准备回执](validation/human-preflight-20261023/README.md)。当前协议独立冻结 Specialist/Meta/反思输出额度，候选与整轮修复分账；human build 不要求 S2，S2 仅用于三个评价分区。正式来源和文本契约已推进，真实模型准入仍有阻塞；下文“没有真实调用”等表述属于其原架构审计时点。

2026-10-23 human-only 变更：当前构建入口只接受人工评审原文＋规则组织，旧 AI bootstrap/induction/seed/任意候选状态恢复已经删除；历史配置与结果继续追溯。F/E 共用准入 corpus，N 是无记忆对照；角色包装与 bundle 已升级 v2。新入口、宿主只读账本、缓存认证、严格计量门及离线/真实证据状态见[最新审计与代码版本回执](audits/2026-10-23-human-hardening/README.md)。下文此前 v3/AI 构建和多 lane 自动回退内容是迁移前架构记录；多 lane human 编码尚需独立适配，不会自动启用。

源码核对日期：**2026-10-23**；目录：`AgentReview_0930`；分支：`0930`。以下说明针对本次提交所含代码。样本量、模型、轮数、并发与预算由具体冻结协议决定；代码能力、配置、历史实测与当前服务在线分别核对。本次没有启动模型服务或执行付费模型调用。

当前系统是**一个共享候选池进化同一份 MemoryProgram，五个固定角色分别构建自己的记忆，完整 Final Review 由 CoCo 评分，开发反馈再推动下一轮程序变异**。`research_v2` 是当前搜索实现；`memory_evolution` 包目前主要提供 Embedding 适配。

```mermaid
flowchart TD
    ENTRY[显式冻结协议与 PilotRun] --> SEARCH[SharedEvolution：共享候选池与谱系]
    BUILD[build：关闭记忆的五角色经验] --> MEMORY[同一候选 MemoryProgram 构建五份角色快照]
    SEARCH --> HOST[APISharedBackend]
    HOST --> MEMORY
    MEMORY --> REVIEW[当前论文：Query / Read → QUAL CLAR SIGN ORIG POL]
    REVIEW --> FINAL[Meta 汇总或 concat → 完整 Final Review]
    FINAL --> SCORE[官方 CoCo：Split → Classify → Judge]
    SCORE --> STATIC[完整有效 static 回执准入；Paper. 选择 Champion]
    STATIC --> SEARCH
    SEARCH --> ROTATE[父代在 rotating 论文重新评价]
    ROTATE --> REFLECT[M★ 反思 → 程序差异 → 固定策略与沙箱验证]
    REFLECT --> HOST
    SEARCH --> FREEZE[冻结程序、记忆、生成身份与评分条件]
    FREEZE --> TEST[独立 final-test 输出与报告]
```

## 当前入口与模块

部署入口是 [pilot_0930.py](../deployment/pilot_0930.py) 的 `PilotRun`，显式接收协议和产物目录，负责预检、锁、状态、中断、搜索、最终评价与报告。[config/active-pilot.json](../config/active-pilot.json) 仍指向 `0930-pilot-streaming-resume/protocol.frozen.json` 和 `artifacts/pilot-0930-streaming-resume/`；这是历史运行选择，不表示最新源码已经由该协议验收。

模块入口是 `python -m agentreview.research_v2`，当前暴露 `shared-experiment` 与 `experiment-report`；前者支持 `preflight/run/final-test`。协议由 [experiment_protocol.py](../AgentReview/agentreview/research_v2/experiment_protocol.py) 解析，运行前还要匹配实现哈希与输入身份。修改源文件后，旧冻结协议不会自动授权新源码运行。

| 模块 | 当前职责 |
| --- | --- |
| [shared_evolution.py](../AgentReview/agentreview/research_v2/shared_evolution.py) | 单候选池与谱系、三条随机流、父代抽样、完整评价准入、Champion 与恢复 |
| [shared_experiment.py](../AgentReview/agentreview/research_v2/shared_experiment.py) | build、快照、五角色、Final Review、CoCo、反思输入及系统冻结 |
| [memory.py](../AgentReview/agentreview/research_v2/memory.py) | 经验来源验证、角色快照、Query/Read、预算及检索回执 |
| [review_preparation.py](../AgentReview/agentreview/research_v2/review_preparation.py) / [meta.py](../AgentReview/agentreview/research_v2/meta.py) | 固定角色上下文组装与完整最终评审合成 |
| [mstar_adapter.py](../AgentReview/agentreview/research_v2/mstar_adapter.py) / [program_patch.py](../AgentReview/agentreview/research_v2/program_patch.py) | 显式 M★ 反思、顺序应用程序差异、验证及最多三次修复 |
| [reviewer_runtime](../AgentReview/agentreview/reviewer_runtime/) | bubblewrap 沙箱、独立角色运行时与受控工具 |
| [development_coco.py](../AgentReview/agentreview/research_v2/development_coco.py) / [worker](../AgentReview/agentreview/research_v2/development_coco_worker.py) | 独立进程调用原版 CoCo，保存完整阶段及评分回执 |
| [paper_pipeline.py](../AgentReview/agentreview/research_v2/paper_pipeline.py) / [request_admission.py](../AgentReview/agentreview/research_v2/request_admission.py) | 可选 v3 持久化队列、独立审稿与评分 worker、跨进程请求限流 |
| [embedding.py](../AgentReview/agentreview/research_v2/embedding.py) / [embedding_remote.py](../AgentReview/agentreview/research_v2/embedding_remote.py) | 本地向量编码或显式远程 FP32 编码、缓存与计算身份 |

`llm.py` 负责 API 调用，`experiment_requests.py` 负责请求身份、缓存、重试与原始响应，`token_accounting.py` 约束完整输入下的模型容量。当前默认生成模型配置为 `deepseek-v4.1-flash`，实际运行按冻结协议的模型和返回身份检查。

## 数据、记忆与审稿边界

| 分区 | 用途 | 允许影响 |
| --- | --- | --- |
| `build` | 无记忆角色 Review，再由候选写入记忆 | 五份角色快照的经验来源 |
| `static` | 同一固定论文集上的完整 CoCo 评价 | 候选分数、父代概率、Champion |
| `rotating` | 每轮重新评价所选父代 | 反思输入与程序变异 |
| `sealed_test` | 系统冻结后打开最终阶段资产 | 独立最终报告 |

`_bootstrap()` 复用固定无记忆策略生成的 build 经验；每个新候选从同一来源重建五份快照。候选继承父代源码与谱系，不继承父代可变知识库。`build_memory_snapshot()` 拒绝跨角色、rotating 与 test 来源；后端当前传入 `evaluation_paths=[]`，不应描述为每条经验都经 CoCo 纠错后入库。

当前 `mutable_scope=memory` 允许改变 KnowledgeItem/Query Schema、KnowledgeBase 读写和四段记忆指令。五个角色与 `plan_review` 的非记忆策略 AST 由宿主验证。三种 seed 为：`vector_search`（向量召回完整经验）、`llm_summarizer`（先固定检索命中，再调用 LLM 总结）、`experience_learner`（离线结构化经验，按角色取前若干项，不进行向量排序）。Query 可由协议选择 deterministic 或 instruction 模式，后者增加一次模型调用。

五角色为 QUAL（质量）、CLAR（表达）、SIGN（意义）、ORIG（原创性）、POL（规范）。它们共享程序版本，分别恢复自己的快照、生成查询并读取记忆；client、Toolkit 与 sandbox 独立。Meta 等五份 Review 齐全后生成完整 Final Review，无独立记忆池；协议还支持 `concat` 合成。S2 是否提供外部上下文以具体协议为准，已发布 NSNet 小流程采用 `s2_mode=off`。

CoCo 只评分完整 Final Review，没有五套角色 fitness。Split/Classify 沿用作者专用权重，官方提示、解析、恢复、分类与计分机制保持冻结身份；Judge 按既有授权由 GPT-5-Mini 替换为 DeepSeek，结果是 **CoCo 指标与 DeepSeek Judge**，不等于原论文 Judge 分数。完整同 epoch 评分回执才能进入选优，公共评分故障暂停晋升。

## 自进化与冻结

初始三个记忆 seed 完成 static 评价后入池；无记忆标签和 `coco-native` 是对照，不进入初始进化池。父代按完整 static `Paper.` 做 softmax 抽样；每轮重新在 rotating 样本执行父代，将分数概览、按协议选择的详细案例、五角色轨迹、Final Review 和谱系交给 M★。启用详细案例选择时优先低分论文。模型输出程序差异或完整 Python 表示，宿主顺序应用差异，检查固定策略并实际执行沙箱验证；首提案后最多修复三次。

有效子代从 build 重建快照，再在同一 static 集完整评价。完成有效评价的低分候选也入池，只有严格更高分才替换 Champion。失败候选不补零。`freeze()` 保存 Winner、程序、快照、模型与生成身份、评分条件及晋升规则；`final-test` 核验冻结系统后才开放最终阶段资产，输出保存在独立目录，不回写本轮搜索。

## 最新执行层：审稿与评分解耦

只有显式选择 `shared-api-execution-v3` 才进入新 `PaperPipeline`；v2 保留原耦合执行路径，没有执行配置时也不会自动启用 v3。选父代、反思、子代评价与入池仍按依赖顺序执行。

```mermaid
flowchart LR
    P[待评价论文] --> R[有界审稿 worker 池]
    R --> F[五角色 + 完整 Final Review]
    F --> T[持久化不可变 ticket]
    T --> Q[有容量上限的 READY 队列]
    Q --> S[独立 CoCo worker 池]
    S --> C[逐篇完整 assessment]
    C --> V[完整 cohort 校验与聚合]
```

队列先持久化再交接，容量提供反压。每论文记录 `pending/generating/review_ready/scoring/scored/failed`；恢复校验 cohort、候选、程序、快照、原五角色、Final Review 和评分回执身份，完整已完成回执可复用。任一论文失败或缺失都会阻止完整 cohort 准入。最新改动补齐评分接管落盘失败、失败记录再次写入失败的异常传播，以及结果 `run_id` 和原五角色集合检查；build 阶段也按角色 worker 预算并行生成经验。

请求限流通过共享目录和文件锁约束不同进程对同一 endpoint 的总请求数。使用同一服务的宿主与 CoCo worker 必须共用 admission root。服务端 `max_num_seqs`、HTTP 准入数、论文 worker 数是不同参数。

| v3 配置 | 审稿 / CoCo / READY / 角色 worker | Classify / Split / Ark 全局请求上限 |
| --- | --- | --- |
| [execution.rollback-8.json](../config/0930-throughput-v3/execution.rollback-8.json) | 2 / 2 / 4 / 2 | 16 / 4 / 8 |
| [execution.verified-16.json](../config/0930-throughput-v3/execution.verified-16.json) | 2 / 2 / 4 / 2 | 16 / 4 / 8 |
| [execution.target-32.json](../config/0930-throughput-v3/execution.target-32.json) | 2 / 2 / 4 / 2 | 32 / 4 / 8 |

配套 `services.*.json` 将 Classify/Split 配置在 `14298/14299`，改变服务端并发档位。这些是保留的工程配置；`verified-16` 文件名不代表本次完整 CoCo 或单论文链路已验收，`target-32` 也不代表已测得 32 并发收益。

## Embedding：远程选项与固定计算身份

只有协议包含 `embedding.remote_service` 才选择 `RemoteFP32Embedding`，否则使用原本地 Qwen3-Embedding 适配。远程模式固定原模型 revision、FP32、batch=1、4096 维、last-token pooling 与 L2 归一化。

远程 GPU 路径只接受已验证范围内的输入，配置上限不超过 1843 tokens。更长且未超原模型长度的文本走 CPU；特定传输故障或 429/502/503/504 仅将首次遇到的新文本转 CPU。每个已缓存文本永久绑定原 CPU/GPU lane、计算 fingerprint 与向量 SHA-256；身份变化、缓存损坏或超原最大长度会失败，不会静默截断或在恢复时重算已有向量。跨进程锁与独立 `.remote-fp32-v1` 命名空间避免混用历史 SQLite 缓存。

本次提交补充协议层的远程模型身份、token 范围与有限正数超时检查，包括拒绝 NaN 和 Infinity。Embedding 接口测试通过不构成完整五角色审稿及 CoCo 验收。

## 部署工具与证据边界

[`throughput_services_0930.py`](../deployment/throughput_services_0930.py) 提供独立配置的 plan/status/start/stop，启动前检查目标 GPU 是否空闲；[`validate_throughput_0930.py`](../deployment/validate_throughput_0930.py) 是有预算的单论文工程验收入口，校验服务和源码身份，执行记忆恢复、五角色、Meta、CoCo，并检查完成后恢复不重复产生计费请求。它不启动 `SharedEvolution`。

`config/0930-throughput-v3/single-paper.protocol.frozen.json` 与 `frozen-review-input.json` 保留原工程输入身份，依赖本地模型、环境和未全部发布的资产。**本次增加超时校验后，旧单论文协议的 runtime 哈希不再等于本次源码，后续执行需创建新的冻结协议，保留历史回执原身份。** 这些历史配置还存在 GPU 7 重叠：Classify 选择 6、7，远程 Embedding 选择 7、1；资源门会拒绝占用下启动，后续验收需要先解决资源安排。

本地 2026-10-10 的 `artifacts/throughput-implementation-20261010-v1/implementation-result.json` 记录 `partially_validated_blocked_resources`、`formal_ready=false`。Embedding 子验收已完成，但新完整单论文验收在服务预检阶段受阻、模型请求数为零。尚缺 target-32 受控复测、同一完整评审的 CoCo 质量回归、新单论文完整评分与恢复回执、正式预算和配置冻结。本次不改变这些历史结论。

已发布的 [实验汇报](experiment-sharing/README.md) 与 [NSNet 三轮调用详解](experiment-sharing/NSNet案例_三轮调用与提示词变更详解.md) 对应 2026-10-09 冻结源码：开发集晋升未转化为优于最佳 seed 的最终成绩，最终仅 3 篇且存在历史暴露。三个 `no-memory-*` 标签是相同无记忆方法的重复调用。这些结果不能作为本次 v3 代码的吞吐或泛化验证。

本次 GitNexus 可见仓库只有 AgentFlow，没有 AgentReview 索引；本文调用关系均经本仓库源码复核。

## 2026-10-23 本次验证

相关 11 个测试文件通过 **89 项测试、25 项子测试**；增加有限正数超时检查后，协议测试文件重跑通过 **13 项测试、29 项子测试**。扣除重复项，本次覆盖 **90 项测试、46 项子测试**，包含队列容量、崩溃恢复、落盘失败、完整 cohort、五角色身份、快照恢复、远程故障路由、缓存损坏与 NaN/Infinity 拒绝。模型响应和向量使用测试替身，不能将其计作真实模型全流程。

```bash
PYTHONPATH=AgentReview:deployment /data/xyj/envs/coco-original/bin/python -m pytest -q \
  AgentReview/tests/test_embedding_remote.py \
  AgentReview/tests/test_performance_execution_v3.py \
  AgentReview/tests/test_research_v2_experiment_protocol.py \
  AgentReview/tests/test_research_v2_throughput.py \
  AgentReview/tests/test_research_v2_shared_evolution.py \
  AgentReview/tests/test_research_v2_shared_final_test_boundaries.py \
  AgentReview/tests/test_research_v2_shared_memory_contract.py \
  AgentReview/tests/test_research_v2_shared_coco_integration.py \
  AgentReview/tests/test_research_v2_shared_validation_budget.py \
  AgentReview/tests/test_pilot_0930.py \
  AgentReview/tests/test_pilot_lifecycle.py

CUDA_VISIBLE_DEVICES='' PYTHONPATH=AgentReview:deployment \
  /data/xyj/envs/coco-original/bin/python -m pytest -q \
  AgentReview/tests/test_research_v2_experiment_protocol.py
```

两份新增部署脚本均以 `python -s -B <script> --help` 检查实际脚本入口。本次没有重跑完整测试仓库、模型调用或实验，不修改历史 protocol、评分配置身份与实验回执。

## 2026-09-30 历史架构与修复记录

以下保留 2026-09-30 的设计、修复与验收背景；其中“当前”“本次”指原记录日期，不代表 2026-10-23 服务状态或最新源码的模型验收结果。

## 模块职责

`PilotRun` 持有 `protocol_path` 与 `root` 两个路径，负责运行生命周期。每个实例拥有独立目录，`config/active-pilot.json` 选择当前实例。数据准备、服务配置和实验运行分别位于 `pilot_data.py`、`coco_services.py` 和 `pilot_0930.py`。

`SharedEvolution` 管理一个共享候选池和一条谱系。父代按同一固定评价集的完整 CoCo `Paper.` 成绩抽样；轮换集提供反思反馈。成功执行并完成评分的子代加入候选池，静态成绩决定 Champion。三个独立随机流分别记录父代、轮换样本与详细案例选择。

`APISharedBackend` 将阶段请求落实到 Memory、Review、Meta、CoCo 和 Reflection。`llm.py` 负责方舟调用，`experiment_requests.py` 负责请求身份、缓存、重试与原始响应，`token_accounting.py` 计算完整输入下的模型容量。Embedding 在独立模块中完成向量生成与缓存。

`reviewer_runtime` 执行候选记忆程序。固定角色与 `plan_review` 由宿主验证；候选在 bubblewrap 沙箱中使用列出的工具接口。每个角色分别构建与加载记忆。

`development_coco.py` 和 worker 调用官方 CoCo，并保存完整评分回执。官方源码、训练权重、提示、解析与评分算法沿用既有冻结版本。DeepSeek Judge 替换身份继续写入协议。

## 一轮自进化的数据流

| 阶段 | 输入 | 输出与记录 |
|---|---|---|
| 父代选择 | 候选池、完整固定集 Paper. 成绩、随机流 | 父候选 ID 与随机流位置 |
| 轮换评价 | 父程序、轮换论文、冻结记忆 | 五角色轨迹、Final Review、CoCo 回执 |
| 反思 | 父程序、真实开发反馈、谱系、当前接口说明 | 原始模型文本、修改声明、V4A 差异 |
| 程序应用 | 父 Python 源码与差异文本 | 完整候选源码及相对当前源码的 diff |
| 验证修复 | 候选源码、固定策略、实际沙箱输入 | 编译与写入检索结果、错误反馈、修复响应 |
| 候选评价 | 通过验证的程序、build 经验、固定论文集 | 五份独立记忆、Final Review、CoCo 逐篇成绩 |
| 选择与报告 | 完整评分回执、父子程序、前一最优成绩 | 共享池、Champion、逐轮配对差值 |
| 最终测试 | 搜索完成后的冻结系统、封存论文 | 独立测试成绩与最终比较 |

模型程序变异采用 M★ 的差异文本格式。宿主通过 `extract_program → apply_program_patch → validator` 生成和检查可执行程序。源码提取顺序为最后一个 V4A block，随后采用上游完整 Python block 表示。反思初次生成后最多修复三次；运行错误使用相同验证步骤。

## 已落实的根因修复

### 显式反思实现

旧适配在运行时修改 AST、构造临时模块、替换全局函数，并通过字符串替换修正原始提示。这使实际执行逻辑分散在载入器、上游文件与替换字符串之间。

现在 `mstar_adapter.py` 直接表达请求、提取、验证和修复循环；`mstar_prompts.py` 一次性描述实际宿主接口；`program_patch.py` 负责程序差异应用。provider 与 validator 通过参数传入。代码采用 M★ 上游流程的显式移植，上游 commit、文件哈希、许可和适配范围记录在 `vendor/mstar/manifest.json`。

### 完整顺序应用程序修改

原差异依赖在一次调用内将结果存为按文件名索引的映射。重复声明 `program.py` 时，后一操作覆盖了前一操作的结果。之前的防御规则通过额外模型请求重排格式。

现在每个文件操作接收前一操作的完整输出，在内存中按顺序执行。整组操作成功后才交付结果。历史失败响应现已一次重放成功，新增 schema、指令和读写逻辑全部进入最终源码，真实沙箱验证通过。记录见 [repeated-update-replay/result.json](../metadata/architecture-0930/repeated-update-replay/result.json)。

### 执行验证与模型容量各自负责

原静态切片推断将字符串解析、文本处理与输出截断混为同一种语法，合法的 JSON 围栏解析会触发误报。

当前静态检查负责结构、固定审稿策略与可用能力；隔离沙箱负责实际写入、查询和执行错误；token 预算负责完整请求的上下文容量。Python 切片按其语言语义执行。完整论文、原始模型响应与记忆条目选择继续由宿主保存和校验。

### 运行路径与结束状态

旧启动器通过修改模块全局路径切换部署，中断处理只覆盖普通异常，`KeyboardInterrupt` 后仍落盘为 `running`。

当前 `PilotRun` 显式接收路径并在新目录中建立锁。中断记录为 `stopped`，运行错误记录为 `paused`，服务前提状态记录为 `blocked`。`status` 将 PID 与进程开始时间共同核对，已经退出的进程显示 `interrupted`，原状态记录继续保留。

### 报告关联实际候选

反思耗尽修复时，搜索器需要保留父程序作为谱系依据；旧报告直接把这份占位程序当成本轮改动。

当前反思失败携带轨迹身份，报告读取最后一次实际验证的候选源码，展示 `validation_failed`、每次验证错误、原始响应和实际 diff。评分列来自完整 CoCo 回执，候选生成失败以失败状态展示。

## 目录与历史证据

| 路径 | 用途 |
|---|---|
| `config/active-pilot.json` | 当前协议和输出目录的选择 |
| `config/0930-pilot-streaming-resume/protocol.frozen.json` | active-pilot 选择的历史恢复协议 |
| `artifacts/pilot-0930-streaming-resume/` | active-pilot 选择的历史运行目录 |
| `config/0930-throughput-v3/` | v3 执行、服务档位与历史工程验收输入 |
| `config/0930-pilot-local/protocol.frozen.json` | 9 月 30 日本机协议身份 |
| `artifacts/pilot-0930-local/` | 9 月 30 日小规模实验产物 |
| `config/current-pilot/protocol.frozen.json` | 架构整理完成时的协议快照 |
| `metadata/local-pilot-0930/` | 本机部署身份与实际 CoCo 验收 |
| `artifacts/architecture-0930-acceptance/` | 独立 API 适配验收 |
| `metadata/architecture-0930/` | 失败复现、回归、源码归档和保留校验 |
| `artifacts/pilot-0930-coco-upstream/` | 上一轮真实评分与失败记录 |

本次整理移除了动态载入的 M★ 执行副本、混合部署专用启动器、旧整套实验启动器、重复 systemd 模板与孤立的 InternalEvaluation 数据类。源码修复前归档覆盖本次涉及的运行文件和配置；现有 CoCo 文件与历史协议继续保留原字节。

当前提示、说明与新增接口文档采用肯定式职责描述。执行错误记录保留原始错误文本，便于重放与定位。

## 2026-09-30 历史验证范围

行为测试覆盖多段差异顺序应用、完整 Python 表示、未知接口修复、三次修复耗尽、正常字符串解析、实际写入检索、运行中断、目录独立、失败候选报告及原有审稿评分契约。

整仓回归通过 **309 项测试和 101 项子测试，耗时 86.81 秒**。一次真实 DeepSeek 请求返回完整 Python 程序，**110.428 秒**完成生成和沙箱验证。该候选还通过五角色分别写入、非空检索及快照恢复验证；这组补充验证使用结构化模型测试响应和确定性测试 embedding。

15 篇完整基础输入全部通过容量审计。整仓回归、真实响应重放、独立 API 验收与来源校验统一记录在 [验收汇总](../metadata/architecture-0930/validation.json)。API 验收覆盖程序生成与执行；自进化效果以后续固定集和独立测试的 CoCo 配对成绩衡量。
