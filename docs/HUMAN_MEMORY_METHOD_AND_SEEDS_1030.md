# 1030 人工评审记忆构建方法与自进化 seed 说明

日期：2026-10-29。源码基线：`1030` 分支，HEAD `c0119422c4bf9ac23c3aa6035bd981772759fa75`。本文解释当前 human 实现和待运行的小规模比较设计；本文编写时尚无本轮新实验结果，服务部署、配置准备和离线验证均不能替代真实评审与 CoCo 评分结果。

## 1. 本次要检验什么

本次研究人工评审作为记忆原料的效果，同时区分“加入人工记忆”与“进化组织方法”的作用。

| 最终组别 | 记忆来源与组织方法 | 用途 |
| --- | --- | --- |
| N | 不注入记忆；保留同一套非记忆条件 | 无记忆对照 |
| F_matched | 同一冻结人工语料，使用初始固定组织规则 | 衡量人工原文记忆的效果 |
| E_matched | 同一冻结人工语料，使用搜索选出的 Champion 组织规则 | 衡量组织规则自进化的额外效果 |

F/E 在最终生成前冻结全部配对，要求非记忆 prompt、corpus、query、reader、tokenizer、embedding 及计算身份一致，并匹配注入记忆的 token 增量。上下文上限是 2048 tokens，不代表每次恰好注入 2048 tokens。N 不需要补齐无意义文字来匹配长度。

F_matched 相对 N 反映当前设置下“加入人工记忆”的整体差异，其中也包含上下文长度变化；E_matched 相对 F_matched 才是控制记忆 token 增量后的组织方法比较。本设计没有 AI 原料对照组，因此不能由它单独得出“人工原料优于 AI 原料”的结论。小规模结果仅作初步效果检查。

源码：[最终配对入口](../AgentReview/agentreview/research_v2/shared_experiment.py)，257–269、898–951 行；[配对条件校验](../AgentReview/agentreview/research_v2/human_comparison.py)，89–130 行；[协议限制](../AgentReview/agentreview/research_v2/experiment_protocol.py)，308–325 行。

## 2. 原料如何进入记忆库

```mermaid
flowchart TD
    A[OpenReview 原始 train.jsonl] --> B[抽取具备 scores 的 Reviewer 正文]
    B --> C[家族隔离与原文哈希验证]
    C --> D[冻结同一人工评审 corpus]
    D --> E[候选 organize 返回原文字段与坐标]
    E --> F[宿主校验并从原文截取精确子串]
    F --> G[Embedding 与五角色索引]
    G --> H[标题及摘要确定性查询]
    H --> I[固定 reader 选择原文片段]
    I --> J[五角色评审及 Meta 汇总]
    J --> K[CoCo 评分]
```

### 2.1 原始语料与准入

正式来源限定为宿主可信路径 `/data/xyj/shengao/OpenReview/train.jsonl`，而不是清洗后句子索引视图。消息必须满足：

- `speaker == Reviewer`，payload 中存在 `scores`。
- `payload.value` 中有准入的非空文本字段。
- 绑定原始文件 SHA-256、JSONL 行号、thread/message 定位、原始消息与字段哈希。
- 绑定已核查的论文家族、版本及评测集合身份。

选中一篇构建论文后，必须保留该篇所有满足准入条件的评审消息，不能只挑某条评审。作者回复、未携带评分的讨论和 meta-review 不满足该消息准入条件。导出文件缺少可验证的官方 note 身份，因此“具备评分的 Reviewer 消息”是结构性定义；源码明确记录 `official_note_not_verified_in_export`，不把本地派生 ID 说成已核验的官方 review ID。

源码：[来源定义与抽取](../AgentReview/agentreview/research_v2/human_review_source.py)，20–32、115–143、421–427、435–495 行。

准入正文包含以下字段的原始字符串，或仅包一层 `{"value": 原始字符串}` 的内容：

`review`、`main_review`、`strengths`、`weaknesses`、`questions`、`limitations`、`strength_and_weaknesses`、`strengths_and_weaknesses`、`clarity,_quality,_novelty_and_reproducibility`、`needs_ethics_review`。

独立摘要字段、未知字段及评分值不进入正文索引。原始消息仍作为溯源记录保存；候选组织函数只能看到准入正文字段。

### 2.2 防止同论文及版本泄漏

构建论文必须与 Static、Rotating、Sealed Test 三个实际评测清单隔离。校验比较论文 ID、已知版本 ID、work family、规范化标题和原始资源路径。家族证据必须绑定实际文件与审查依据，不能仅声明 `passed`。同一冻结构建语料中一个已解析家族只选一篇论文。

源码：[家族证据验证](../AgentReview/agentreview/research_v2/human_review_source.py)，268–305 行；同文件 509–563 行校验 corpus、家族唯一性和完整来源清单。

## 3. 初始固定规则究竟怎样构建

当前初始算法 seed 只有 `human-rule-field-paragraph-v1`，实现位于 [human_rule.py](../AgentReview/agentreview/research_v2/seeds/human_rule.py)。

1. 依原始字段顺序处理，每个字段按空行划分段落。
2. 段落主体再按最多 1024 个 Unicode 字符切块。纯空白片段并入前一真实块；若在开头则并入后一个真实块，避免静默丢掉空白。并入后块长可能超过 1024 字符。
3. 用完整字段名或独立标题行匹配角色词表；一段可路由多个角色。
4. 未确定角色时，路由 `ALL`，即向五个角色开放该原文片段。
5. 返回 `source_id/field/start/end/target_roles/group/order`，其中 `start:end` 是 Unicode 字符的半开区间。初始规则的 `group` 为 `paragraph`。

五角色为 QUAL（质量）、CLAR（清晰度）、SIGN（意义）、ORIG（原创性）、POL（政策与伦理）。目标角色是系统组织标签，不是原始人工评审者的身份，也不把派生 classify 标签当作人工角色真值。

下面是解释源码行为的**人工编写示例，不是本轮数据或模型输出**。假设 `value.review` 包含三个空行分隔的短段落：

```text
Quality:
The experimental controls need explanation.

Clarity:
The notation should be defined before use.

The paper discusses quality estimation as its task.
```

| 原文段落 | 初始路由 | 原因 |
| --- | --- | --- |
| `Quality:` 开头的段落 | QUAL | `Quality:` 是独立标题行，去掉冒号并统一大小写后精确匹配 |
| `Clarity:` 开头的段落 | CLAR | 独立标题精确匹配 |
| 最后一段普通正文 | ALL | 正文出现 `quality` 不构成独立标题，不能据此猜测角色 |

以上短段落各形成一个 span，段落间空白属于前一段。切块与路由均不改写原文；候选也没有返回自写正文的接口。对初始固定规则，宿主另外要求全部准入字符覆盖率为 100%。

源码：[固定规则](../AgentReview/agentreview/research_v2/seeds/human_rule.py)，56–107 行；[坐标物化与初始覆盖校验](../AgentReview/agentreview/research_v2/human_organization.py)，163–214、346–351 行。

### 3.1 谁负责正文与向量

候选只能提交坐标描述。宿主校验字段、边界、角色和元数据，再从自己的可信原文副本截取精确子串，计算文本及来源哈希。候选不能提供正文、向量或 token 计数。构建全程生成式正文请求数为 0；Embedding 是编码过程，仍需真实服务与计算身份验证。

每个候选重新运行组织函数，接收同一份完整冻结 corpus；可以复用的只是绑定精确输入文字与计算身份的编码缓存。不能把旧候选的任意状态或旧 AI snapshot 直接当作人工记忆。

snapshot 绑定 `corpus_id`、候选代码身份、`organization_plan_hash`、原文与字段哈希、角色索引、Embedding/计算身份、reader 配置与 tokenizer。实际编码次数、缓存命中和耗时在独立 invocation receipt 中记录，不能仅根据 snapshot 相同就推断发生了重新编码。

源码：[构建入口](../AgentReview/agentreview/research_v2/human_memory.py)，32–83 行；[宿主物化与快照身份](../AgentReview/agentreview/research_v2/human_memory_runtime.py)，485–546 行。

## 4. 当前 reader 固定，不参与进化

每篇论文、每个角色使用确定性 query：论文标题与摘要去掉首尾空白后，以换行连接。角色维度用于选择对应角色的记忆索引。

| 固定项 | 当前实现 |
| --- | --- |
| 查询次数 | 每次 invocation 最多一次 |
| 排序 | 余弦相似度降序，同分按 `item_id` 排序 |
| 候选数 | top20 |
| 总记忆上下文 | 最多 2048 tokens，包含来源标记和使用规则 |
| 邻接扩展 | 每个命中前后各最多 128 tokens；全部邻接片段合计最多 512 tokens |
| 重叠处理 | 同一原文字段的重叠片段合并 |
| 摘要 | 主实验固定关闭，`summary_enabled=False` |

最终插入的是原文片段及宿主添加的来源标记与使用规则。使用规则要求将历史评审作为检查方向，针对当前论文逐条核验证据，不能直接迁移历史论文的缺陷。当前实现不调用生成模型来改写或摘要检索结果。

源码：[确定性 query](../AgentReview/agentreview/research_v2/memory.py)，39–43 行；[reader 查询与拼接](../AgentReview/agentreview/research_v2/human_memory_runtime.py)，439–452、678–703、721–819 行；[正式协议固定配置](../AgentReview/agentreview/research_v2/experiment_protocol.py)，308–325 行。

## 5. 自进化改变什么

唯一允许修改的代码是 `KnowledgeBase.organize(self, source)` 的函数体。校验会擦除该函数体，再比较候选与固定基线的完整 AST；其他函数、导入、schema、提示词和策略变化都会被拒绝。

| 可以进化 | 保持固定 |
| --- | --- |
| 原文 span 的选择与切分边界 | 冻结人工原料与原文正文 |
| span 的目标角色路由 | query、Embedding 身份与检索算法 |
| span 的 group/order | reader 次数、top-k、上下文预算、无摘要策略 |
| 在纯规则语言内实现上述逻辑 | `plan_review`、非记忆提示词、角色与 Meta 流程、CoCo 语义 |

候选接收的是单条 Review 的 `source_id`、`fields` 和 `field_order`，不接收评分、评测元信息、路径或工具。每条 Review 独立执行两次并比较结果；不确定性或超时会失败。组织函数不能调用 LLM，也不能访问外部状态。五角色全空的候选会拒绝；进化候选允许选择部分原文，初始固定规则额外要求全覆盖。

组织变化会改变索引粒度、角色可见片段及固定检索下的命中结果，因此可能影响评审；这属于组织规则进化，不能表述为“检索器本身进化”。

源码：[可变范围与纯规则限制](../AgentReview/agentreview/research_v2/human_organization.py)，48–160、313–351 行。

一轮搜索的实际过程是：按 Static 的完整 `Paper.` 分数通过 softmax 采样父候选，在 Rotating 子集重新评审和评分，形成分数与轨迹反馈，由反思模型提出新组织代码，通过契约校验后对新候选进行 Static 评估。候选池保留可比较的有效候选；Champion 由 Static 分数决定，子候选不必来自上一轮 Champion。最终冻结系统后才能打开 Sealed Test。

源码：[父选择、轮次与 lineage](../AgentReview/agentreview/research_v2/shared_evolution.py)，29–36、225–241、356–446 行；[反思输入与代码产物](../AgentReview/agentreview/research_v2/shared_experiment.py)，680–750 行。

## 6. 算法 seed 与随机 seed 的区别

### 6.1 算法 seed：当前只有一个

`human-rule-field-paragraph-v1` 是初始组织程序名称。正式协议要求恰好这一种初始程序，旧 AI 构建算法不属于当前可运行算法组。

源码：[当前 seed 清单与旧入口拒绝](../AgentReview/agentreview/research_v2/memory.py)，8–28 行；[初始程序身份校验](../AgentReview/agentreview/research_v2/experiment_protocol.py)，382–393 行。

### 6.2 随机搜索 seed：0、1000、2000 已准备，尚待运行

本轮小规模重复搜索已在 pending 配置中采用 `0/1000/2000`，三次都从同一个 human 算法 seed、相同冻结 corpus 和相同评测集合开始，各自保存候选池、反思历史、lineage、失败账本和 Champion。这里的数字区别不代表三套原料或三种算法。

当前实现中 `evolution.random_seed` 控制父候选采样与 Rotating 子集抽样。若显式配置 `sha256-separated-python-random-v1`，则由总 seed 派生 parent、rotating、reflection 三条独立随机流，持久化状态与抽样次数；reflection 流用于低分病例选择中的同分打破。旧式配置则使用 `random_seed + ordinal` 分别初始化相关抽样。

本轮 Rotating 池恰为 10 篇，每轮 sample size 也为 10，因此三个 seed 每轮使用相同的论文 ID 集合；随机流可以改变顺序，不能把它描述为不同的论文子集。详细反思病例取 1 篇，低分并列时才由 reflection 随机流打破并列。主要需观察后续父候选选择、反思输出、组织代码与 Champion 是否产生实际差异；完全相同也应如实报告。

**三个 seed 已生成待运行协议，尚未启动或产生结果。** 旧 pending 配置中的 `20261023` 和历史三搜索文档不能充当本轮运行凭证。种子可复现宿主侧抽样决策，也不等于保证外部模型输出逐字相同。

源码：[随机流与决策持久化](../AgentReview/agentreview/research_v2/shared_evolution.py)，68–91、373–408 行。旧三搜索入口 [three_search_study.py](../deployment/three_search_study.py) 第 46 行仍校验 `[0, 1000, 2000]`；实际使用前需重新绑定本轮 human 配置与运行凭证。

## 7. 各随机 seed 应怎样比较与报告

每个 seed 都应独立回答“产生了什么不同、这些不同有没有进入模型上下文、评分是否变化”，不能只展示最终 Champion 分数。

| 层次 | 必须记录的内容 | 如何解释 |
| --- | --- | --- |
| 起点 | corpus ID、算法 seed、初始 program hash、评测清单与模型身份 | 确认重复搜索的初始条件一致 |
| 搜索路径 | 每轮 parent ID、完整 lineage、Rotating ID 列表、反思病例及选择规则 | 解释不同 seed 为何收到不同反馈 |
| 代码变化 | 父子 program SHA-256、`organize` 源码 diff、`duplicate_parent_code` | 识别未改动或重复提案，避免将轮数当作有效创新数 |
| 记忆变化 | 原文 span 总数、各角色条目数、字符覆盖率、文本/计划/快照 hash | 区分代码变化、切分变化与角色路由变化 |
| 检索变化 | 命中 source/span ID、最终片段、token 数、F/E 配对数、零配额率、相同输入率 | 确认组织差异是否实际进入评审请求 |
| 有效配对 | 非零且输入不同的配对数 ÷ 全部论文角色配对数 | 零配额或完全相同的请求不能提供有效的组织差异比较 |
| 评分变化 | Static 选优分数；Sealed Test 的 N/F/E 逐篇 `Paper.` 与配对差值 | 分开报告开发选优和最终测试，禁止用 Static 增益代替测试增益 |
| 运行质量 | 完整成功论文数、失败/修复次数、用时、模型请求与编码/缓存统计 | 说明可用数据范围、代价和缺失，失败论文不补零冒充完整评估 |

最终配对汇总代码已有 `identical_input_pairs`、`effective_nonzero_nonidentical_pairs` 等统计入口，见 [shared_experiment.py](../AgentReview/agentreview/research_v2/shared_experiment.py) 320–329 行。种子报告应在既有完整凭证基础上计算比例，明确分母。

如果 Champion 保持初始规则，或 F/E 的最终请求完全一致，应明确写“本次未形成有效组织差异”。如果已有不同组织和不同检索文本但小规模得分没有提升，应如实报告“观察到结构变化，尚未观察到收益”。三个 seed 的最终组均应完整报告；不能根据 Sealed Test 结果再次挑出一个 seed，再把它描述为独立测试结论。

## 8. 本轮状态边界

本文完成的是当前源码方法核查及报告规范，未新增实验分数。远程 CoCo/Embedding 部署、生成模型占位符配置、实际配置冻结、服务验收、搜索启动与 N/F/E 评分须由各自的新日志和收据证明。后续报告必须将“配置就绪”“服务可用”“已启动”“完整评估完成”“观察到收益”分别陈述。

待本轮真实实验产生完整产物后，再填写各 seed 的路径差异、原文 span/检索差异和配对分数；在此之前不预判人工记忆或自进化有正收益。
