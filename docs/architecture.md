# AgentReview 架构与人工审查指南

本文对应当前工作区源码。AgentReview 是一个可安装的 Python 项目：人工评审原文构成冻结记忆来源，五个固定角色审稿，Meta 汇总完整评审，CoCo 提供开发选优与最终评价。演化只修改原文组织程序。

构建入口是 [pyproject.toml](../pyproject.toml)，操作入口见 [README](../README.md)，改动范围见 [清理说明](cleanup.md)。文档中的配置模板不代表已通过真实模型验收。

## 1. 标准目录与职责

```text
configs/
scripts/
src/
  agentreview/
    operations/
    services/
    resources/
      prompts/
      identities/
    research_v2/
      seeds/
      vendor/
    reviewer_runtime/
  memory_evolution/
tests/
docs/
pyproject.toml
```

| 位置 | 职责 |
|---|---|
| `src/agentreview/research_v2/` | 实验协议、人工原文、组织与读取、审稿、评分、演化和持久化 |
| `src/agentreview/reviewer_runtime/` | 候选 Python 的隔离执行、受限工具、CPU/内存/调用预算 |
| `src/agentreview/operations/` | 实验编排、真实 token 校准、配置加载、进程状态和监控 |
| `src/agentreview/services/` | 单 lane embedding 服务及精确归属的 CoCo 进程管理 |
| `src/agentreview/resources/` | 随 wheel 分发的固定提示和身份 JSON |
| `src/memory_evolution/` | 完整输入编码、计算身份、向量缓存等底层适配 |
| `scripts/` | 六个薄入口，只负责源码导入和调用包内 `main()` |
| `configs/` | 通用模板；机器私有实例用 `*.local.json`，不纳入 Git |
| `tests/` | 生产行为、来源隔离、预算、冻结、恢复和命令入口的回归 |
| `docs/` | 当前架构与清理说明，保留语义化文件名 |

源码不再依赖旧大目录提供导入路径，也不要求启动者设置 `PYTHONPATH` 才能执行 `scripts/`。安装后可直接使用 pyproject 声明的 console commands；测试路径也由同一配置管理。

## 2. 命令、配置和环境

| 入口 | 包内实现 | 主要行为 |
|---|---|---|
| `agentreview` | [cli.py](../src/agentreview/research_v2/cli.py) | 底层单次搜索、最终评价和派生结果报告 |
| `scripts/study.py` / `agentreview-study` | [study.py](../src/agentreview/operations/study.py) | `prepare / freeze / run / status` |
| `scripts/calibrate.py` / `agentreview-calibrate` | [calibration.py](../src/agentreview/operations/calibration.py) | 非评价文本的真实 API token 校准与准入凭据 |
| `scripts/monitor.py` / `agentreview-monitor` | [monitor.py](../src/agentreview/operations/monitor.py) | 从已有状态与回执派生监控结果 |
| `scripts/tunnels.py` / `agentreview-tunnels` | [tunnels.py](../src/agentreview/operations/tunnels.py) | 显式 SSH 隧道，验证监听者身份 |
| `scripts/embedding_service.py` / `agentreview-embedding` | [embedding.py](../src/agentreview/services/embedding.py) | 完整输入、固定 FP32 单 lane 编码服务 |
| `scripts/coco_service.py` / `agentreview-coco` | [coco.py](../src/agentreview/services/coco.py) | 明确 GPU 分配下的 CoCo 服务计划、启动、状态、停止 |

配置分为三层：仓库模板描述字段；私有配置填入现场参数；冻结产物绑定实际输入、模型、预算与源码。三者不能互相替代。

[path helpers](../src/agentreview/research_v2/paths.py) 统一处理工作区与文件位置。相对路径对显式工作区解析；工作区默认是当前目录，可由 `AGENTREVIEW_WORKSPACE` 指定。部署配置中的环境变量显式展开，未设置则拒绝。冻结和原始证据读取不会隐式改写文件内容或哈希。

| 变量 | 用途 |
|---|---|
| `AGENTREVIEW_INPUTS` | 外部已准入的人工来源、分区 receipt 与运行所需输入 |
| `AGENTREVIEW_RAW_TRAIN` | 宿主明确批准的人工评审原始导出 |
| `AGENTREVIEW_RESPONSE_MODEL` | 库默认响应身份；正式配置仍必须完整冻结 |
| `AGENTREVIEW_COCO_ROOT` | 官方 CoCo checkout |
| `AGENTREVIEW_SPLIT_MODEL`、`AGENTREVIEW_CLASSIFY_MODEL` | 对应的官方模型资产 |
| `AGENTREVIEW_BERT_MODEL`、`HF_HOME` | 评分及本地模型缓存 |
| `AGENTREVIEW_CACHE_DIR` | 可写的用户缓存目录 |
| `AGENTREVIEW_SCORING_PYTHON`、`AGENTREVIEW_SERVING_PYTHON` | 显式运行环境，保留 virtualenv 身份 |

其它服务与 SSH 变量见 [.env.example](../.env.example) 和模板。凭据只从环境或私有文件载入。Python/SSH 工具通过运行环境定位；系统进程设施由平台根目录推导，源码不固化机器挂载目录。

## 3. 数据与信任链

代码仓不携带正式论文数据、来源准入材料、运行观察和冻结实例。它们属于外部输入包。历史材料原样移出后仍保留原身份，不能直接当作本结构下已重新迁移、可恢复的新输入。

[human_review_source.py](../src/agentreview/research_v2/human_review_source.py) 核验原始 message、字段、来源哈希、研究家族、评价分区和 corpus 身份。生产 `load_verified_corpus()` 必须对宿主批准的原始导出重新核对；不再沿源码祖先目录猜测数据位置。测试 fixture 明确标注测试身份，不能进入正式宿主。

[experiment_protocol.py](../src/agentreview/research_v2/experiment_protocol.py) 绑定 build、static、rotating、sealed_test 四个分区，并按研究工作、版本、标题与正文身份检查重叠。开发只验证最终集合的身份元数据；真正的最终正文和参考资产在系统冻结门槛通过后才打开。

当前通用 study 模板对应一份预注册的小规模设计：125 篇来源论文、470 条人工评审、5/10/20 评价分区；三个随机 seed 为 0/1000/2000，每次允许 3 个新候选尝试，所有 arm 关闭 S2。这些约束由 study 编排执行，底层协议并不把所有数据集都限制为这个规模。

## 4. 主调用链

```mermaid
flowchart TB
    CONFIG[显式配置与外部输入包] --> FREEZE[来源 / 校准 / 服务 / 源码冻结]
    FREEZE --> CORPUS[VerifiedCorpus]
    CORPUS --> ORG[共享 organize 程序]
    ORG --> PLAN[SpanPlan]
    PLAN --> HOST[宿主原文提取与固定编码]
    HOST --> MEM[五份角色记忆视图]
    PAPER[冻结论文] --> QUERY[固定 Query]
    MEM --> READER[固定 Reader 与读取账本]
    QUERY --> READER
    READER --> ROLES[QUAL / CLAR / SIGN / ORIG / POL]
    PAPER --> ROLES
    ROLES --> META[Meta 完整 Final Review]
    META --> COCO[官方 Split / Classify / Judge]
    COCO --> RECEIPT[完整逐篇评价回执]
    RECEIPT --> SELECT[开发候选选择]
    SELECT --> REFLECT[M★ 反思与有限修复]
    REFLECT --> ORG
    SELECT --> GATE[全部独立搜索冻结]
    GATE --> TEST[最终 N / F_matched / E_matched]
```

主要协调实现是 [APISharedBackend](../src/agentreview/research_v2/shared_experiment.py) 与 [SharedEvolution](../src/agentreview/research_v2/shared_evolution.py)。共享的是一份候选程序和谱系；各角色的记忆、读取身份和可变运行状态独立。

## 5. 组织程序与隔离执行

初始程序位于 [human_rule.py](../src/agentreview/research_v2/seeds/human_rule.py)。唯一可演化位置是 `KnowledgeBase.organize(self, source)` 的函数体。[human_organization.py](../src/agentreview/research_v2/human_organization.py) 将该函数体从 AST 中剔除后比较其余程序，防止候选同时修改 imports、schema、reader、指令或审稿策略。

程序返回 `source_id / field / start / end / target_roles / group / order`，表示原文字段中的半开字符区间。宿主从已批准原文提取内容，不接受候选自造的记忆正文；去重、顺序、覆盖和角色分配均记录来源身份。

[sandbox.py](../src/agentreview/reviewer_runtime/sandbox.py) 通过独立进程和 bubblewrap 限制网络、宿主文件、CPU、内存与工具访问。正式构建不能以关闭隔离换取成功。AST 检查、宿主授权和进程隔离分别承担不同约束。

## 6. 构建、编码与宿主读取

[human_memory.py](../src/agentreview/research_v2/human_memory.py) 每次重新执行候选组织，生成不可变 bundle、五份快照、编码 receipt 和 build receipt。构建不调用 LLM，不总结或改写人工原文；相同文本的向量缓存只有在计算身份一致时复用。

[RemoteSingleLaneEmbedding](../src/agentreview/research_v2/embedding_single_lane.py) 和 [VerifiedHumanEmbeddingAdapter](../src/agentreview/research_v2/human_memory_runtime.py) 验证远端身份、完整输入、4096 维有限归一向量，以及 FP32、SDPA、batch=1、last-token pooling 等计算契约。超容量拒绝，不截断、不换 lane、不自动改成本机 CPU。

固定 reader 在该角色可见条目中做 cosine 排序，稳定消歧并取最多 top-20；同一来源字段的相邻扩展前后各不超过 128 token，总扩展不超过 512 token，工具读取与最终记忆块受 2048 token 约束。只允许一次确定性 query，不允许通过重开 session 获得新预算。

[human_host.py](../src/agentreview/research_v2/human_host.py) 管理经验证 corpus、授权快照和 `HostReadLedger`。读取先 claim，再保存完成结果；scope 绑定论文、角色、快照、reader 和计算身份。认证存储、文件锁与原子写入支撑精确重放。失败后的相同 scope 不会自动清零重试。

## 7. 五角色、Meta 和请求管理

固定角色来源为 [REVIEW_Request.md](../src/agentreview/resources/prompts/REVIEW_Request.md)，Meta 来源为 [META_SYNTHESIS_Request_v2.md](../src/agentreview/resources/prompts/META_SYNTHESIS_Request_v2.md)。[reviewer_identity.py](../src/agentreview/reviewer_identity.py) 核对原文 SHA，按固定顺序形成身份。

[review_preparation.py](../src/agentreview/research_v2/review_preparation.py) 冻结完整 messages 和检索 provenance；[review.py](../src/agentreview/research_v2/review.py) 保存请求、响应和 Specialist Review；[meta.py](../src/agentreview/research_v2/meta.py) 校验结构与引用后确定性渲染完整 Final Review。Meta 不是第六个可演化角色；失败不能静默切换另一种汇总方式而沿用同一身份。

[llm.py](../src/agentreview/research_v2/llm.py) 接受显式模型配置，要求响应 model 匹配、唯一 choice、完整 stop 和非空正文。SDK 隐式重试关闭，重试由宿主管理。

[experiment_requests.py](../src/agentreview/research_v2/experiment_requests.py) 在请求前持久化 reservation，核验成功结果后才可缓存复用。已预留但返回不确定的请求不算“未发出”，恢复不能清零。HTTP 次数、墙钟 deadline 与并发槽分别由 [runtime_limits.py](../src/agentreview/research_v2/runtime_limits.py)、[transport_observer.py](../src/agentreview/research_v2/transport_observer.py)、[request_admission.py](../src/agentreview/research_v2/request_admission.py) 管理。

[token_accounting.py](../src/agentreview/research_v2/token_accounting.py) 使用随包 tokenizer 计数；[human_token_admission.py](../src/agentreview/research_v2/human_token_admission.py) 验证外部真实校准。实际完整输入与冻结输出额度放不下时拒绝，不通过裁剪论文或临时缩小输出掩盖问题。

## 8. CoCo 评分

[development_coco.py](../src/agentreview/research_v2/development_coco.py) 将完整 Final Review 交给独立官方 checkout，冻结源码、模型、环境及参考资产；worker 以模块方式在独立 stage 目录运行。官方提示、解析、缺失尾段恢复、分类、fallback 和评分保持原语义。

Split/Classify 使用官方专用权重。Judge 沿用显式授权的 DeepSeek 替换，结果应标为 CoCo 指标与替换 Judge，不能直接宣称等同原论文原 Judge。

评价必须覆盖原定全部论文，具有正确 epoch、候选、快照、review、model、scoring 和 provenance 绑定；失败不补零，不用成功子集平均分选优。多 worker 回执经 [cohort_receipt.py](../src/agentreview/research_v2/cohort_receipt.py) 合成后再次校验完整集合。选优指标是完整 Final Review 的标准 `Paper.`。

## 9. 演化、冻结与恢复

```mermaid
flowchart LR
    POOL[完整可比候选池] --> PARENT[static Paper. softmax 选父代]
    PARENT --> ROTATE[持久化 rotating 抽样及随机流]
    ROTATE --> SCORE[评价父代完整 rotating]
    SCORE --> FEEDBACK[允许的开发低分案例]
    FEEDBACK --> MUTATE[M★ 程序变异]
    MUTATE --> CHECK[organize-only 检查及有限修复]
    CHECK --> STATIC[候选 static 全量评分]
    STATIC --> RECEIPT[完整评价回执]
    RECEIPT --> POOL
    RECEIPT --> CHAMPION[冻结 Champion]
```

父代温度严格为正；parent、rotating、reflection 随机流分别持久化。失败 attempt 同样消费预算，不能用成功候选数代替尝试数。human 路径关闭 M★ 内部隐式 compile-fix，候选修复由外层唯一预算所有者计数。

[failure_policy.py](../src/agentreview/research_v2/failure_policy.py) 区分候选违规、单篇失败和共享故障。服务/评分归因未明时暂停比较，不能直接当作低分候选。恢复证据必须绑定原因、修复和验证；受影响比较在统一新 epoch 下重评。

`runtime_identity()` 绑定运行源码；`generation_identity()` 从生成区段、构造和最终配对入口收集方法、同模块函数/类、导入绑定与类声明，保护输出预算和输入 SHA 校验。仅身份元数据函数另行处理，新增动态分派需更新该契约。文件迁移、程序或提示变化后必须建立新冻结身份。

## 10. 最终比较与执行模式

三个搜索必须全部冻结，再打开任一最终测试资产。最终 N 是无记忆对照，F_matched 是初始组织策略，E_matched 是开发选出的 Champion。

[human_comparison.py](../src/agentreview/research_v2/human_comparison.py) 在生成前冻结逐论文、逐角色的完整 prompt；[human_token_matching.py](../src/agentreview/research_v2/human_token_matching.py) 只从宿主已有原文片段的合法前缀中选取实际完整 chat token 增量的共同额度，不补字、不复制原文、不另发请求。无共同非零额度时保留 `t=0` 并报告零暴露、相同输入和有效不同 pair 数。

默认无 execution profile 时按论文、角色顺序执行。显式 profile 可采用 coupled worker 或 [paper_pipeline.py](../src/agentreview/research_v2/paper_pipeline.py) 的有界持久交接；独立 review/score worker、ticket 身份、队列恢复和 endpoint 槽共同维持约束。目录中存在并发实现不表示默认启用。

## 11. 运维与人工审查顺序

CoCo 进程管理核对 PID、UID、启动时间和命令，只操作本部署记录匹配的进程。GPU 启动前核对显存和已有进程，不处理其他用户服务。远端编码与模型服务保持 loopback，通过 SSH 转发访问。

| 顺序 | 阅读位置 | 核心核对 |
|---|---|---|
| 1 | configs → operations.study → experiment_protocol | 配置、预算、分区与外部输入是否明确 |
| 2 | human_review_source → corpus →宿主 raw 配置 | 来源、原文、家族与输入身份是否闭合 |
| 3 | seed → human_organization → sandbox | 是否严格只改 organize，是否越权 |
| 4 | human_memory → human_memory_runtime → human_host | 角色视图、计算身份、token 和读取重放 |
| 5 | review_preparation → review → meta | 固定条件、完整输入输出与引用 |
| 6 | llm → experiment_requests → runtime/admission | 模型 literal、缓存、重试和预算 |
| 7 | development_coco → worker →官方实现 | 官方语义、真实分母与完整回执 |
| 8 | shared_evolution → failure_policy → M★ | 开发选优、attempt、随机流与统一重评 |
| 9 | comparison → matching → final-test | 全部搜索先冻结、配对额度和零暴露报告 |
| 10 | 当前 tests 与 cleanup | 实际覆盖的证据及未执行的真实验收 |

源码与离线测试能够说明其覆盖范围内的行为；它们不能单独证明现场服务可用、全部崩溃情形可恢复、实验完成或记忆具有收益。相应结论需要各自完整的真实运行凭据。
