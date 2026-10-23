# 人工评审记忆：组织进化接口、准入与最小实验方案

日期：2026-10-23。**本文件保留已定稿的设计契约；本轮已进入代码实施，新增 human 模式并进行明确标记的离线替身验证。40/125 名单仍为家族核验待完成的临时名单，真实构建和评测均未启动。** 实现、测试回执与尚缺事项见[实施记录](2026-10-23-human-review-memory-implementation.md)。原始 OpenReview 数据、历史配置和产物保留；运行代码只维护 human；未启动真实模型服务、付费调用或实验。

2026-10-23 后续实施决定：取消维护旧 AI 构建模式。当前只接受显式 human 原文＋规则组织，旧模式、缺失来源及旧快照明确拒绝；历史数据、配置和结果保留。最新实现、问题闭环及真实证据缺口以[根因审计](../audits/2026-10-23-human-hardening/README.md)为准。

## 1. 定稿决定与设计范围

| 事项 | 定稿规则 |
| --- | --- |
| 原文与选择 | 完整准入人工评审原文不可变保存。固定组织基线覆盖全部准入正文，进化候选允许只选择部分原文建立索引，不改变来源、分区或正文。 |
| 组织范围 | 首版 `organize` 每次只处理一条 Review，可修改切分、选择、去重、分组和目标角色路由。 |
| 角色 | 保留 QUAL、CLAR、SIGN、ORIG、POL 固定职责；片段可路由至多个角色，无法明确分类时建立五角色 view。 |
| 原文处理 | 构建阶段只执行确定性规则，不调用生成模型改写、提炼、总结或分类正文；切分规则代码可由 M★ 反思进化。 |
| 读取 | 正常检索仅访问本候选、本角色的已验证只读索引；允许有限、命中锚定的邻接上下文。 |
| 摘要 | 允许检索后摘要，单独保存，不写回原文或快照；主实验使用冻结的同一读取策略。 |
| 来源 | 仅 raw train 中已确定的正式 Reviewer 候选；排除 Author、讨论、meta-review，未核实的独立 summary 字段不入索引。 |
| 资产 | 来源论文缺 Markdown 不构成拒收原因，资产状态单独记录。 |
| 空库 | 单角色空库回退无记忆审稿；五角色合计全空的记忆候选拒绝准入，显式无记忆基线独立存在。 |
| 缓存 | 可复用实际编码输入与模型配置完全相同的不可变向量；每候选重新产生组织结果、索引绑定和快照身份。 |
| 对照与规模 | 最小三组为无记忆、固定人工组织、同语料进化组织；规划 40 篇离线验收和 125 篇 train 构建集，本轮不执行。 |

允许部分索引、多角色路由、缺 Markdown 准入以及旧 experience_learner 不进入新实验，均不再列作待确认事项。剩余工作是补足证据和落实实现。

历史 AI build 链路曾为 `_bootstrap()` 生成五角色 Review，再由候选重建角色快照；当前人类评审读取主要用于 CoCo 参考评分。新方案采用独立来源类型，不伪造成包含 `raw_model_output/model_identity/generation_config` 的 AI SpecialistReview，不把人工语料塞入当前论文正文或 S2。保留共享候选池、固定角色、Meta、原 CoCo 语义和冻结后评价流程。源码导航：[后端](../../AgentReview/agentreview/research_v2/shared_experiment.py)、[记忆](../../AgentReview/agentreview/research_v2/memory.py)、[沙箱 worker](../../AgentReview/agentreview/reviewer_runtime/sandbox_worker.py)。

```mermaid
flowchart TD
    RAW[raw train：正式 Reviewer 原文] --> GATE[来源、字段与家族准入]
    GATE --> CORPUS[同一不可变完整 corpus]
    CORPUS --> ORG[每条 Review 执行 organize]
    ORG --> HOST[宿主验证 span 并回填原文]
    HOST --> KB[本候选五角色只读索引与新快照]
    KB --> READ[本角色实际命中与有限邻接]
    READ --> MATCH[冻结 F/E 成对实际 token 配额]
    MATCH --> REVIEW[五角色审稿、Meta、CoCo]
    REVIEW --> EVO[开发反馈：M★ 只修改组织代码]
    EVO --> ORG
```

图示为目标设计；最终配额物化在 E 冻结后执行，开发搜索与最终三组比较的区别见第 6 节。

## 2. 数据证据与准入

调查依据：[数据报告](../data-audits/openreview-20261023/README.md)、[49,370 篇目录](../data-audits/openreview-20261023/paper-catalog.csv)、[正文核查](../data-audits/openreview-20261023/body-validation.json)。raw train 有 45,470 篇，其中 44,965 篇包含 173,728 条带评分 Reviewer 候选；这些是过滤前规模。clean 是 34,848 篇 train 的派生视图，16,928 篇重建正文在折叠空白后仍有差异，不作为新记忆的正文事实源。

### 2.1 准入顺序

1. 来源文件只能是冻结身份的 `OpenReview/train.jsonl`；逐条校验文件/记录定位和哈希。`test.jsonl`、旧 build 的人工评审、clean 重建正文不准入。
2. 消息必须位于 `reviews[thread][message]`，speaker 严格为 `Reviewer`、含 `scores` 且其准入正文非空。现有全量核查证明这些候选的 `payload.value.*` 有非空文本；scores 只作来源元数据，不把高分当正确性证明，也不按录用结果挑选。
3. 仅冻结白名单内 `payload.value.*` 的人工文本字段。字段包括已有的 review、main_review、strengths、weaknesses、questions、limitations、strength_and_weaknesses、strengths_and_weaknesses、clarity,_quality,_novelty_and_reproducibility、needs_ethics_review 等；实际键表、类型和规则必须随新来源清单固定。未知键隔离，不能自动转正文。独立 `summary_of_the_paper` 先不入索引，原始记录仍完整留存。
4. 排除作者回复、无 scores 的 Reviewer 讨论、AC/PC/Unknown 消息和 meta-review；不使用 clean 的 opinions/classify 充当人工原始角色标签。
5. 排除与本次 static、rotating、final 评价集同论文或同家族的来源；同 ID、已知版本、标题、共享资产等为家族排查证据。已知冲突排除，关系未查清的隔离，不能用“ID 不同”放行。
6. 原先“63 个同标题”按评价记录隔离：63 条最终评价记录实际关联 65 个 train ID，其中 62 篇有正式候选、共 238 条候选。隔离清单保留全部 65 个 ID，不将 63 直接作为待扣除 train 论文数。详见本轮抽样统计附件。
7. 缺 Markdown、缺 PDF 或 arxiv 版本标记单独记录，不作为人工正文的自动拒收条件；无法完成论文家族核验时仍按第 5 条隔离。新 build 必须从 train 选择，不能沿用当前来自 test 的 build 125 篇或 pilot 4 篇名单。

“正式候选”是本地导出结构的识别口径，不补造 OpenReview review note ID 或官方邀请证明。后续来源记录应保留 `provenance_status`；缺失 note ID 时使用明确标注的本地内容派生 ID。

### 2.2 冻结层次

- `HumanReviewSource`：完整原始消息、准入正文原字段、source/field 哈希、文件 SHA-256、行号、thread/message 位置、paper/forum ID、会议年、原始资产状态和家族准入回执。
- `SourceCorpus`：125 篇构建论文及其全部准入 Review 的清单和完整原文。固定与进化组使用完全相同的 corpus hash、字段白名单和分区；候选无权追加其他来源。
- `OrganizationPlan`：候选程序身份、每条 Review 的确定性 span 计划、角色路由、顺序/分组和计划哈希。
- `RoleSnapshot`：宿主验证的计划、回填的精确正文、只读索引、embedding/reader/预算身份和独立 snapshot ID。

原文保存率始终为 100%；它不代表某候选索引覆盖率为 100%。候选未索引的原文仍存在不可变来源层，正常读取不能因此任意访问它。

## 3. 组织接口与固定规则 seed

### 3.1 每条 Review 的组织接口

```python
# 定稿接口；实现与离线验证见实施记录。
KnowledgeBase.organize(source: HumanReviewSource) -> list[SpanPlan]

SpanPlan = {
    "source_id": "本次输入的 source_id",
    "field": "value.review",
    "start": 0,                  # 解码后 Unicode codepoint，含起点
    "end": 100,                  # 不含终点
    "target_roles": ["QUAL", "CLAR"],
    "group": "paragraph",       # 受约束的 token/枚举，不是自由正文
    "order": 0,
}
```

单次调用只可引用传入 Review 的准入字段，不跨 Review 或论文重组。候选不能提交 text/body/summary。宿主验证 source、field、严格整数且非 bool 的半开区间及非空角色集合，再用 `original_field[start:end]` 回填；不 strip、不改换行、不做 Unicode 归一化。原始 JSON 转义字节位置与解码后字符位置分别记录，不混用。

检查字段和片段非空时可用空白判定，但不据此改写正文；只含空白的字段不进入准入正文分母，完整原始记录仍保存。只含空白的片段不作为有效索引条目，固定规则应将分隔符附入相邻非空片段以保持全部准入字段覆盖。

允许多个目标角色，目标角色是宿主记忆归属，不冒称人工审稿人的原始专业角色。`target_roles` 不明确或规则未能分类时，组织接口显式提交 `ALL`，宿主展开为五角色 view；未知角色、越界片段、非白名单字段和夹带自由正文均拒绝。候选允许有意识地不提交某片段；这与提交片段但未分类不同，前者计入未覆盖，后者执行五角色回退。

重叠 span 允许但须计量；完全相同的 source/field/区间/角色去重。对相同冻结输入重复组织必须产生相同规范计划和哈希。组织能力不得访问网络、生成模型或其他 corpus；M★ 可修改组织规则代码，不能修改宿主验证器、来源名单、分区、角色职责、读取实现或预算。

### 3.2 新规则身份

首版固定 seed 定名 `human-rule-field-paragraph-v1`，读取身份为 `human-role-reader-v1`。旧 `experience_learner` 的 AI induction 不进入 human 实验；旧 seed 实现从运行代码删除；其 Git 历史、快照、协议及实验结果保留追溯。

固定组织规则逐一遍历全部白名单正文，以原始字段顺序为序，按字面段落分隔；分隔符附于相邻片段，保留首尾空白。超长段按冻结的 1,024 codepoint 硬边界进一步分割，仍保留全部字符。明确的字段/标题角色词表采用固定、版本化的匹配表；strengths/weaknesses 等通用字段不强行一一映射角色，无明确匹配的片段向五角色建 view。全局区间并集必须覆盖 100% 准入正文，不能静默丢弃空白分隔符或无法分类的内容。

若初切产生纯空白块，按原文顺序合并到前一非空片段；没有前片段则并入后一非空片段。1,024 是初切位置，不是空白合并后的硬长度上限。保留精确区间，不能为满足长度丢掉空格；合并后若超过 embedding 模型输入容量则显式失败并修订物化方案，不静默截断。这样能同时满足有效条目非空和固定 seed 覆盖全部准入字符。

首版规则的明确词表为：quality/correctness/methodology/experiments/reproducibility/质量/方法/实验 → QUAL；clarity/presentation/writing/表达/清晰度 → CLAR；significance/impact/意义/影响 → SIGN；originality/novelty/原创性/新颖性 → ORIG；ethics/ethical concerns/data privacy/plagiarism/anonymity/伦理/隐私/抄袭/匿名性及 `needs_ethics_review` 字段 → POL。只对独立标题行或完整字段键作不区分大小写的固定匹配，不根据正文任意关键词猜角色；多命中取并集，无命中 ALL。原始字段/段落不因匹配而改写。该词表与段落/长段规则一起构成 seed 身份，后续组织候选可改自己的规则，固定组始终保持 v1。

进化组从该 seed 出发，M★ 可改变切分边界、选择、去重、分组、组织顺序和路由；可以只建部分索引。每个候选从同一完整原文重新组织并重建快照。组织规则可演化，不要求复用一次预切分的结果。

### 3.3 正式快照由宿主产生

组织沙箱的任意 `KnowledgeBase.__dict__`、SQLite dump、临时向量集合均不得直接作为 human 快照。宿主只根据验证通过的 span 计划建立原文 store/index；构建阶段生成式正文处理请求必须为 0。仅禁 LLM 无法阻止 Python 改写字符串，因此不能用旧 snapshot 的少量 text 检查代替该接口。

## 4. read 如何访问只读索引

### 4.1 新 human 适配与调用形状

```python
# 保留审稿调用的 context 输出；human 使用宿主只读 facade，见实施记录。
index = toolkit.memory_index()        # 无 corpus/candidate/role 参数
hits = index.query(query.query_text, top_k=20)
entries = [index.expand_hit(h.handle) for h in hits]
selected = index.select_entries([e.handle for e in entries], purpose="context")
return index.render(selected)
```

宿主为每次读取绑定 `corpus_hash + program_hash + organization_plan_hash + snapshot_id + role + current_paper_id + session_id`。工具不接受调用方覆盖这些参数，索引别名只解析到本候选、本角色。query 返回分数、精确片段定位和本会话签发的 handle；select/render 接受可信 handle，不接受任意候选正文。

human reader 在全新运行实例中使用这个只读 facade；不调用旧候选任意内部状态的 restore，不恢复可写 SQLite/Chroma 或旧 collections。保持 read 签名不意味着旧 vector_search/llm_summarizer 可以直接加载新快照。适配后的读取代码、Query schema/构造方式、指令与依赖哈希在固定组和进化组完全相同，M★ 只进化组织规则。

### 4.2 正常访问限制

- 每论文每角色每次 read 最多一次索引 query，top_k 上限 20，冻结排序和相似度并列规则；空查询返回空，不解释为全库枚举。
- 只查询本角色已验证索引，禁止 corpus 路径、list_all、scan、get_source、任意 source ID 读取、SQL 或跨角色/候选/历史快照访问。
- handle 绑定本次 query 和会话，伪造、跨候选、跨角色、跨论文或恢复后复用均拒绝；原始查询/命中回执可存档，但运行时重新签发 handle。
- host 冻结只读工具白名单及累计返回/token/调用预算，不能靠重复 query 或多次扩展绕过限额。

### 4.3 命中邻接上下文

允许从实际命中的原始 span 向同一 `source_id + field` 扩展，邻接可以包含未入索引的原文，但只能作为有限 context envelope。不能跨字段、Review 或论文，不能更换 anchor，扩展结果不得再次作为 anchor 递归扩大。

首版固定规则：每个实际命中按原文字段位置，上文最多 128 tokens、下文最多 128 tokens；每论文每角色整次 read 的邻接文本并集最多 512 tokens，全部纳入 2,048 的最终记忆预算。超额按冻结命中顺序选择，使用固定 tokenizer 和合法原文字符边界；重叠邻接先按来源区间合并，不复制刷预算。上限是设计参数，尚未生成任何运行配置。

宿主记录 anchor、扩展前后区间、来源哈希、上下文 tokens 和预算裁决。邻接不计入 build 索引覆盖，另统计读取暴露覆盖。不能通过选择一个锚点后反复扩展扫描完整原文库。

### 4.4 摘要与当前论文证据

检索后摘要单独保存 read artifact，绑定命中、邻接、选中片段、prompt/model/输出哈希及 token 用量，不写回 corpus 或 frozen snapshot。摘要只接触本次已授权内容，不获得完整原文库访问能力。

首版三组主比较固定使用确定性原文 renderer，不启用摘要，以便严格核对最终注入 token。摘要能力继续保留；后续若启用，必须对两个人工组同时冻结同一摘要模型、提示和预算，作为独立读取协议报告，不能把摘要输入预算相同当作摘要输出注入相同。

历史人工评审只提示检查方向，不是新论文缺陷的证据。角色提示和输出记录要求对每条针对当前论文的批评核对当前全文/可定位证据；没有证据时不把历史论文的问题转移到新论文。该要求需未来真实案例验证，不能由原文可追溯性自动推出审稿正确。

## 5. 覆盖、空库与重复统计

设准入正文原字段集合为 F，字段 f 的长度 L_f 按解码后 Unicode codepoint 计；每个 (source_id, field) 分开计算区间。候选 a、角色 r 的正式索引区间并集记为 U(a,r,f)，跨角色再取并集为 U(a,f)。

| 指标 | 定义 |
| --- | --- |
| 字符索引覆盖 | `sum_f len(U(a,f)) / sum_f L_f`；重复、重叠和多角色副本不重复计数 |
| 论文覆盖 | 至少一个准入 Review 有已索引字符的论文数 / 构建集论文数 |
| 评审覆盖 | 至少一个准入字段有已索引字符的 Review 数 / 准入 Review 数 |
| 完整评审覆盖 | 所有准入正文均被并集覆盖的 Review 数 / 准入 Review 数 |
| 各角色覆盖 | 对 r 分别报告上述字符/论文/Review 覆盖，分母仍是同一冻结 corpus，同时列该角色被路由的来源数 |
| 角色内重叠比例 | `1 - sum_f len(U(a,r,f)) / sum_该角色span len(span)`；分母为 0 时记 N/A |
| 全局重复/重叠比例 | `1 - sum_f len(U(a,f)) / sum_全部角色span len(span)`；包括多角色复制，另列角色内比例和精确重复去重数 |
| 跨角色复制倍数 | `sum_r,f len(U(a,r,f)) / sum_f len(U(a,f))`；分母为 0 时记 N/A |
| 空库 | 每角色 item/Review/paper 数和 empty 标志，五角色全空标志；不把零覆盖报成缺失值 |
| 读取暴露 | 实际注入的命中/邻接区间并集及其来源，和 build coverage 分开 |
| 实际注入 | 每论文每角色的最终 memory block、完整 prompt 差值、摘要/邻接 tokens、是否配平、空角色和输出额度 |

固定 seed 的全局字符和完整评审覆盖必须为 1，角色覆盖可以不同。进化候选允许小于 1，保存未覆盖来源和区间，不偷偷补齐或改变 corpus 分母。相同片段复制给五角色不能把全局覆盖算五次。

单角色无已验证条目时继续执行该角色无记忆审稿：跳过 memory query、检索、扩展、摘要和记忆指令注入，不借其他角色补库。五角色全空的固定/进化候选属于无效记忆候选，主试验拒绝；显式 N 组走独立无记忆身份，不把构建失败伪装成 N。

有索引但本次 query 无命中、或预算裁决后无有效正文时，也不注入空的记忆模板，回退该次无记忆审稿；分别记录 index_empty、query_empty、budget_zero，不能统称为空库或掩盖失败。

## 6. 注入与完整请求预算

### 6.1 固定上限与实际量

首版设计上限 `B_memory=2048` tokens，包含记忆来源标签、分隔符、框架包装、命中和邻接；邻接上限按第 4 节。top_k 是召回数量限制，不代替 token 预算。两个人工组共用 tokenizer、reader、格式、Query、扩展规则和预算。

同时约束 `T_text(final_rendered_memory_block) <= 2048` 与 `0 <= D(a,p,r) <= 2048`；独立文本编码和完整 chat 差值不是同一数，二者都记录并检查，不能用满足其中一个替代另一个。

严格记录 `D(a,p,r) = T_chat(P(a,p,r)) - T_chat(P0(p,r))`：P0 是相同论文、角色、system、全文、S2 和模板的空记忆请求；同时保存独立 memory block tokens、完整 prompt tokens、API 总输入 usage 与编码器身份。这样能计入包装及 chat/BPE 边界。现代码的本地 DeepSeek 计量标记为 local-estimate，不能冒称已获得服务端记忆分项账单；后续须校准与核对 API usage。

完整请求必须满足 `T_chat(P) + O_review <= C_model`，冻结相同审稿输出额度 O_review，不允许记忆更长就自动缩短输出、裁剪论文或 S2。超限显式失败并在生成前解决。当前 [memory_runtime](../../AgentReview/agentreview/research_v2/shared_experiment.py) 的 model context 减 1 上限、只数 read 字符串和 [动态输出容量](../../AgentReview/agentreview/research_v2/token_accounting.py) 不足以证明此新规则已落实。

### 6.2 主比较配平成对实际注入

最终主比较预注册 N、F_matched、E_matched 三组。E 冻结后、任何最终审稿或 CoCo 调用前，对同一完整评价集的每个论文 × 角色，以固定 reader 物化 F/E 的命中、合法邻接与包装。

在同时满足上述两类 2048 上限的同一预注册裁决集合内，选择双方共同可达到的最大 `t(p,r) <= 2048`，宿主验证 `D(F,p,r) == D(E,p,r) == t(p,r)`。裁决集合按同一命中顺序去重、选择片段；若为预算缩短正文，只能取已有命中/合法邻接中的连续原文字串并记录新的 read span，不能改词、拼造摘要、加无意义填充或重复文本。裁决算法和 tokenizer 在看任何最终评分前冻结，不能按评分选择 t。

`t=min(上限, 两组供给)` 只是共同上限，不能代替相等验证。无法物化相等的非零配额、单方空库或只够包装而无正文时，双方该角色取 t=0、回退无记忆；全评价论文保留，逐项记录原因。这类零记忆退化 pair 不计作有效等预算记忆证据。报告实际 t 分布、0 比例、达到 2048 比例与有效非零 pair 数，不声称所有角色都实际注入 2048。

N 不用填充文本来凑预算，真实记忆注入为 0。两个正记忆组固定的是每个 pair 的相等实际配额表，角色间允许 t 不同。配额表、完整 messages 哈希与输出额度须在最终生成前冻结。

若某 pair 的 F/E 最终请求逐字相同，标记 identical-input；其生成分数差不能单独解释成组织方法差异。全部角色退化为零的论文仍保留在主报告，同时明确其对组织差异的有效证据为零，不能把相同无记忆输入的重复调用包装成不同方法。

开发搜索按相同 B 上限、固定读取和 static 集运行，保留每候选实际注入量；开发晋升不能直接称等实际预算收益。若开发阶段也要作 F/E 因果比较，必须使用同样配平规则并单列额外预算。主结论来自冻结后的三组 matched 比较。

本轮不安排自然配额 F/E 的两份额外最终生成；以后若增加，最终将是五组，新增生成及 CoCo 成本必须单列。历史自然配额回执不能直接作为 matched 回执，也不能重复计为独立样本。

## 7. 模型调用、向量缓存与快照身份

构建阶段的导入、组织、角色分类、写入和物化，生成式正文处理请求数必须为 0。M★ 生成组织代码属于反思阶段；检索后摘要、正常审稿属于读取/审稿阶段，分别记账，不能藏进“构建零请求”。

embedding 不属于生成式正文改写，单列模型 ID/revision、tokenizer/输入格式、pooling、归一化、dtype、计算 lane/runtime、编码文本数、唯一输入数、输入 tokens、延迟/设备资源和实际可核费用。无计费依据时记录 unknown，不凭模型名字估算费用。

不可变向量只在实际送入 embedding 的 UTF-8 字节完全一致且完整模型/计算配置相同时复用。仅原始 review ID 相同、文本语义相似、模型名相同或归一化后文本相同都不足；角色前缀、查询模板等若进入编码输入也参与键。不同 CPU/GPU lane 的计算身份不能自动混用。

每个候选重新生成自己的 OrganizationPlan、覆盖统计、角色索引绑定和快照。索引可引用不可变向量，但不能继承前候选可变知识库或用缓存命中跳过规则执行。快照至少绑定 corpus/admission/field policy、候选与组织计划、span 和路由、materializer/index、reader、tokenizer/预算、embedding 身份。组织不同即产生新身份；即使内容恰同，候选、plan 与执行来源也分别记账。

缓存报告区分冷/暖、实际编码/命中/失效，不把暖缓存优势解释为组织算法本身更快。完整请求和产物身份完全相同才可能复用评分回执，须标记 reused/nonindependent；本轮没有产生新构建、向量或评分回执。

## 8. 最小实验对照与解释范围

| 组 | 组织与来源 | 读取与最终评价 |
| --- | --- | --- |
| N：无记忆 | 无人工记忆索引；独立对照身份 | 固定五角色/Meta/S2/模型/CoCo；不注入记忆 |
| F：固定人工组织 | 同一冻结 125 篇 train corpus；human-rule-field-paragraph-v1，全覆盖准入正文 | human-role-reader-v1；matched 实际 token 配额 |
| E：同语料进化组织 | 同一 corpus；从同一规则 seed 出发，M★ 只进化 organize，可选择部分片段 | 与 F 完全相同 reader、Query、评价集、扩展/预算；matched 配额 |

两个人工组共同冻结 read 代码及依赖、Query schema/文本构造、top_k、相似度与并列排序、允许的邻接、包装与 token 裁决。主比较不启用摘要；固定角色职责、非记忆审稿策略、输出额度、Meta、S2、CoCo 版本与已授权 Judge 身份不变。数据划分、评价论文集合和顺序在组织搜索前固定，不能针对 E 删掉空角色或低分论文。

E-F 衡量在共同 matched 配额下切分、选择、组织和路由这一整套组织进化的增量，不单独归因某个切分技巧；F-N 衡量在同一冻结 E 所导出的实际暴露配额条件下，相对 N 的记忆效应，不能当作固定人工系统自然部署的总体效应。这三组不直接证明人工语料优于 AI 语料，也不因历史暴露而自动证明未见泛化。主指标沿用完整 Final Review 的 CoCo Paper.；报告逐论文配对差、覆盖/预算退化、调用和费用，不补零、不隐藏失败。组织尝试数、随机种子、评审输出额度和总费用需在未来新协议中显式冻结，本轮未启动该协议。

matched 差值解释为共同实际暴露配额条件下的差异；若 E 的空角色或低供给降低共同配额，必须同时报告这一事实，不能推成自然部署配额下的完整组织收益。不得因零配额较多而只挑非零论文作为主指标分母。

## 9. 40 篇离线验收与 125 篇构建集抽样计划

选择 40 篇作为 30—50 范围内的首版离线验收计划，另选 125 篇 train 构建计划。按 ICLR 2017—2025、NeurIPS 2021—2024 共 13 个会议年份分层。40 篇每层至少 3 篇，剩余 1 篇给规划池最大层；125 篇每层至少 9 篇，剩余 8 篇给规划池最大的 8 层，并列按会议名/年份稳定排序。

方案定稿阶段仅计算候选池和配额；代码实施阶段另生成明确标记的 40/125 临时名单，未形成正式 corpus。使用测试原文与测试 embedding 的组织、编码及读取验证仅属于离线验证，未执行真实构建或效果评测。完整家族证据未齐时，统计余池仅叫 metadata planning pool，不能叫“已正式准入”。附件：[完整离线统计](../data-audits/openreview-20261023/human-memory-sampling-availability.json)、[13 层配额与资产统计](../data-audits/openreview-20261023/human-memory-sampling-availability.csv)、[隔离关联清单](../data-audits/openreview-20261023/human-memory-sampling-quarantine.csv)。

| 规划口径 | 论文数 | 准入候选评审数 | 状态 |
| --- | ---: | ---: | --- |
| raw train 有正式候选的基数 | 44,965 | 173,728 | 去重/家族过滤前 |
| 排除当前评价已知关联 71 篇及缺标题 1 篇后 | 44,893 | 173,453 | 仅按当前评价已知证据计算的诊断余池 |
| 再保守隔离其余 OpenReview test 的已知关联 123 篇后 | 44,770 | 172,976 | 本轮配额规划池，全体仍待完整家族门 |
| 额外隔离历史暴露/旧 build 关联的保守替代池 | 44,489 | 171,954 | 单列分析，不冒称用户要求的全部必要排除 |

第二、三行是不同保守度的离线统计，非已批准 corpus；对其余 test 关联的额外隔离明确单列，不把它混成当前评价集的 71 篇。规划池有 44,051 个以 ID/标题/共享资产及已有 family 信息连接的代理组，不能将其称作完整研究家族；缺完整 Markdown 的有 18,762 篇（41.91%），没有据此排除。

| 会议年份 | 规划池论文 | 无完整 Markdown | 离线验收配额 | train build 配额 |
| --- | ---: | ---: | ---: | ---: |
| ICLR 2017 | 189 | 1 | 3 | 9 |
| ICLR 2018 | 671 | 5 | 3 | 9 |
| ICLR 2019 | 1,261 | 13 | 3 | 9 |
| ICLR 2020 | 2,257 | 1 | 3 | 9 |
| ICLR 2021 | 2,674 | 20 | 3 | 10 |
| ICLR 2022 | 3,060 | 37 | 3 | 10 |
| ICLR 2023 | 4,598 | 35 | 3 | 10 |
| ICLR 2024 | 6,936 | 1,156 | 3 | 10 |
| ICLR 2025 | 11,200 | 5,570 | 4 | 10 |
| NeurIPS 2021 | 2,388 | 2,388 | 3 | 9 |
| NeurIPS 2022 | 2,511 | 2,511 | 3 | 10 |
| NeurIPS 2023 | 3,091 | 3,091 | 3 | 10 |
| NeurIPS 2024 | 3,934 | 3,934 | 3 | 10 |
| 合计 | **44,770** | **18,762** | **40** | **125** |

剩余名额按每层现有代理组容量排序后分配；当前代理组顺序与论文数顺序给出相同配额。所有层的已知代理组容量均超过该层两组配额之和，只能证明元数据层面的计划可行，不能替代完整家族审计后的容量证明。

家族审计完成后，按 `SHA256(UTF8(seed + NUL + purpose + NUL + stratum + NUL + resolved_family_key + NUL + paper_id))` 排序，哈希相同再按 paper_id 排序。设计 seed 为 `human-memory-20261023-v1`，purpose 分别为 `offline_acceptance_40` 和 `train_build_125`，stratum 使用 `<conference>|<year>`（例如 `ICLR|2025`），对应表中的会议年，NUL 为单字节 0。每层先取离线验收，跳过已选家族；再排除验收批的全部家族成员、用 build purpose 对剩余池排序，保证两组 paper/family 互斥。每篇保留全部准入 Review，不按人工分数或 decision 选评审。若隔离/家族合并造成某层不足，冻结前明确重算配额，不静默借 test 或旧 build 补齐。定稿阶段未执行抽样；实施阶段只产生按已知代理组去重的临时名单，没有冻结 resolved_family_key 对应的正式名单。

40 篇的规则优先级为：先冻结场景定义、处理顺序、最低数量、特征判定和层配额；逐场景填补覆盖缺口，在仍有配额的层中按该场景初始支持比例、剩余配额、层名选层，再取满足场景的层内哈希最小者。达到场景下限后按层内哈希补齐剩余配额；不可满足则失败，不事后人工替换。125 篇在排除验收样本及已知家族后按分层哈希选择。实际场景规则和临时名单见[抽样回执](../data-audits/openreview-20261023/human-memory-provisional-v1/README.md)。

40 篇应覆盖：单字段长 review 与多字段表单、缺 Markdown、首尾空白/分隔符/Unicode、长段、不同角色路由和无法分类五角色回退。按元数据特征在层内分配，缺 Markdown 目标至少 10 篇；其余可重叠。重叠/越界/伪造 handle、部分覆盖、单角色空库和全空候选使用从这 40 篇原文派生的测试计划，不靠修改原始数据制造新“真实样本”。场景数与独立论文数分别统计。

125 篇覆盖全部 13 层，每篇使用全部正式 Review，缺 Markdown 不排除；报告最终各层评审数、正文长度、来源类型及资产状态。离线验收集用于契约/回归，不作为 static 选优或 final 效果数据；效果评价的 static/rotating/final 与两组样本都按家族隔离。

## 10. 实施接口映射与未来验收门

| 位置 | 实现职责（实现与离线结果见实施记录） |
| --- | --- |
| 新 human 来源模块与离线导入器 | 原始字段、哈希、准入/家族回执与冻结 corpus |
| experiment_protocol.py / shared_experiment.py | 新来源模式、organize-only 演化范围、三组和预算身份；跳过 AI build |
| memory.py / program_checks.py / program_validation.py / mstar_prompts.py | organize/span 契约、固定 reader/策略、全覆盖 seed 与部分覆盖候选 |
| reviewer_runtime/sandbox.py / sandbox_worker.py / toolkit.py | human 只读 facade、可信 handle、邻接和预算；不 restore 任意状态 |
| 新 human seed、materializer 和 reader | 宿主回填原文、独立索引和覆盖/空库统计 |
| 冻结、报告与缓存身份 | corpus/plan/reader/token/模型分开绑定，matched 配额与独立回执 |

未来离线门至少验证：原文/字段/span 相等、固定 seed 覆盖 100%、不同合法规则产生可追溯的新计划和快照、部分覆盖被允许、全空被拒绝、单角色空无记忆回退、未知 summary/作者/讨论/test/同家族被拒、跨作用域/过期 handle 拒绝、邻接不能递归扫描、累计预算不能绕过、摘要不改原文、精确向量缓存复用且组织结果重新产生、最终 messages 的 token 配平与相同输出额度。

设计定稿阶段只检查文档、元数据和附件；本轮代码实施另完成明确标记的测试替身验证，见实施记录。这些结果不替代正式准入样本验收或真实模型回执。

## 11. 仍缺少的证据与关闭条件

| 缺口 | 所需证据 |
| --- | --- |
| 全量论文家族准入 | 对拟抽样 train 来源和完整评价集的版本/家族链接、冲突处置、未解决隔离清单；现有 1,461 条评价 manifest 记录虽有 family/version/hash 字段，仅 7 条列出 self 之外版本，train 目录又缺完整 family/version/全文 hash，不能据此证明无泄露 |
| 来源字段与原始 note 身份 | 正式候选导出来源说明、完整字段白名单审计；summary 保持隔离，不因缺证阻止已核实 value 字段规则定稿 |
| 40/125 实际样本 | 家族门通过后的正式可复现名单、层内选择与替补回执；已生成的 40/125 临时名单仍为 family_audit_pending |
| 新接口和只读隔离 | organize/materializer/read facade 已实现并用测试替身验证；仍缺正式 40 篇样本验收、生产隔离环境和真实构建零生成式请求回执 |
| token 与预算 | 独立配平及固定输出预检已用离线数据验证；仍需正式 tokenizer/chat encoder 身份、服务端 usage 校准和真实评价集配额统计 |
| embedding 与缓存 | 精确缓存及跨候选独立快照已有替身验证；仍需生产完整计算身份与真实编码/命中/费用回执 |
| 实验效果与成本 | 新协议下 N/F/E 的完整真实评审、Meta、CoCo、配对结果、实际开销；历史实验不能替代 |

以上均是缺少的证据或尚未实现的工作，不是把用户已决定的规则重新交回确认。固定/进化原文保留、部分选择、多角色路由、空库、无 Markdown 准入和三组设计已定稿。
