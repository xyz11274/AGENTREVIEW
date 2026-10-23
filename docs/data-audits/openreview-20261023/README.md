# OpenReview 本地论文、人工评审与数据架构调查

调查日期：2026-10-23。数据目录：`/data/xyj/shengao/OpenReview`。本报告来自本地全量 JSONL 扫描、文件元数据遍历和当前 AgentReview 分区身份核对；没有联网补数、模型处理、PDF 解压或源数据修改。

**原始 train 与 test 共 49,370 个唯一论文 ID、187,860 条带评分 Reviewer 评审候选，覆盖 ICLR 2017–2025 和 NeurIPS 2021–2024。** `train_clean` 是 train 的派生子集，不是一份新增论文集合。数据存储实际为 JSONL 加文件系统资产，未在该目录发现独立数据库文件或服务定义。

对应的 [修改方案与已确认决定](../../plans/2026-10-23-human-review-memory.md) 单独维护。本轮只生成文档及统计附件，未实施人工记忆构建。

## 阅读与证据入口

| 目的 | 文件 |
| --- | --- |
| 查全部论文、标题、会议、年份和评审条数 | [paper-catalog.csv](paper-catalog.csv)，49,370 行，约 15 MB |
| 按源文件和会议年份复算数量 | [by-conference-year.csv](by-conference-year.csv) |
| 核对全量统计、数据 SHA-256、重复与清洗关系 | [inventory.json](inventory.json) |
| 核对字段结构和类型频次 | [source-schema.json](source-schema.json) |
| 看 13 个会议年份的真实评审字段与短摘录 | [review-examples.json](review-examples.json) |
| 看 NSNet 的 4 条完整人工评审候选 | [NSNet-human-reviews.json](NSNet-human-reviews.json)，仅作调查样例 |
| 核对正式候选正文与 meta-review 的递归正文统计 | [body-validation.json](body-validation.json) |
| 核对完整展开树、空目录和文件类型 | [expanded-assets.json](expanded-assets.json) |
| 核对每条论文引用的实际文件状态 | [source-asset-coverage.json](source-asset-coverage.json)、[会议年份资产表](asset-coverage-by-conference-year.csv) |
| 核对多论文共用正文路径、目录外孤立资产 | [catalog-validation.json](catalog-validation.json) |
| 核对与当前实验分区的 ID、版本 ID、标题命中 | [partition-overlap.json](partition-overlap.json) |
| 核对 human 方案的 40/125 分层配额、代理家族与隔离数 | [新抽样统计](human-memory-sampling-availability.json)、[分层 CSV](human-memory-sampling-availability.csv)、[隔离关联 CSV](human-memory-sampling-quarantine.csv) |
| 核对附件字节身份 | [checksums.sha256](checksums.sha256) |

目录表保留每个源文件的行号和消息计数，原始人工评审正文仍在原 JSONL；不需要把全部正文再次复制成另一份库。所有来源路径与原始位置都可从目录表回查。审计 JSON 中保留本轮 `/tmp` 工作文件位置，持久附件对应关系以上表为准。

## 统计口径

- 一行有效 JSON 对象算一条论文记录，去重论文以非空字符串 `id` 计数。三份文件均没有重复 ID、无效 JSON 或缺失 ID。
- “正式评审候选”指 `reviews` 中 speaker 为 `Reviewer` 且 payload 含 `scores` 的消息。它是本地结构识别口径，导出数据没有足够的原始 note ID、邀请或提交历史来逐条认证官方正式身份。
- 其他 Reviewer 发言、Author 回复、AC/PC/Unknown 等发言、独立 `metareview` 分开计数，不混入正式候选。
- 所有正式候选的 `payload.value.*` 都有非空正文和至少一个非空评分值。其 `summary_of_the_paper` 另计；没有“只靠 summary、value 正文为空”的候选。
- 年份取 `conference` 的会议年，不取文件修改时间或 `tcdate` 的日历年。`content.title/abstract` 既有字符串，也有 `{"value": ...}` 包装，目录表已解包。
- 论文 ID 去重不等于研究家族或同一论文版本去重。以下数字是数据规模，尚不是获准入库的实验规模。

## 源文件、论文与评审规模

| 文件 | 论文记录/唯一 ID | 带评分 Reviewer 候选 | 其他 Reviewer | Author 回复 | Meta 消息 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `train.jsonl` | 45,470 | 173,728 | 103,496 | 349,336 | 57,483 |
| `train_clean.jsonl` | 34,848 | 132,596 | 65,652 | 234,501 | 41,234 |
| `test.jsonl` | 3,900 | 14,132 | 8,808 | 28,434 | 5,115 |
| 原始 train + test，clean 不重复计入 | **49,370** | **187,860** | **112,304** | **377,770** | **62,598** |

train 中 44,965 篇包含正式候选，另有 505 篇没有；test 的 3,900 篇和 clean 的 34,848 篇均包含正式候选。train 与 test 的 ID 交集为 0；clean 的所有 ID 都在 train，train 比 clean 多 10,622 篇。

原始 train + test 还有 3,817 条其他 speaker 消息，分别属于 AC、PC、Unknown。Meta 消息的递归非空正文数为 train 41,053、clean 30,363、test 4,215；Meta 的空白、缺失和嵌套字段不能按普通 Reviewer 正文直接处理。

## 会议与年份明细

下表“合计论文”为原始 train + test；clean 仅作子集对照。两个评审列使用上述带评分 Reviewer 候选口径。

| 会议年份 | train 论文 | clean 子集 | test 论文 | 合计论文 | train 评审 | test 评审 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ICLR 2017 | 190 | 189 | 300 | 490 | 574 | 915 |
| ICLR 2018 | 718 | 668 | 300 | 1,018 | 2,025 | 905 |
| ICLR 2019 | 1,279 | 1,252 | 300 | 1,579 | 3,853 | 911 |
| ICLR 2020 | 2,294 | 2,260 | 300 | 2,594 | 6,853 | 922 |
| ICLR 2021 | 2,714 | 2,657 | 300 | 3,014 | 10,362 | 1,146 |
| ICLR 2022 | 3,122 | 3,038 | 300 | 3,422 | 12,010 | 1,151 |
| ICLR 2023 | 4,655 | 4,582 | 300 | 4,955 | 17,459 | 1,116 |
| ICLR 2024 | 7,104 | 5,808 | 300 | 7,404 | 26,890 | 1,138 |
| ICLR 2025 | 11,371 | 6,453 | 300 | 11,671 | 45,553 | 1,191 |
| NeurIPS 2021 | 2,468 | 2,426 | 300 | 2,768 | 9,591 | 1,146 |
| NeurIPS 2022 | 2,524 | 2,501 | 300 | 2,824 | 9,257 | 1,073 |
| NeurIPS 2023 | 3,095 | 1,328 | 300 | 3,395 | 13,840 | 1,335 |
| NeurIPS 2024 | 3,936 | 1,686 | 300 | 4,236 | 15,461 | 1,183 |
| 合计 | **45,470** | **34,848** | **3,900** | **49,370** | **173,728** | **14,132** |

test 在 13 个会议年份中各有 300 篇。这里只统计本地包，不据此推断这些会议的全部投稿数量。

## 实际数据架构

这是按论文聚合的半结构化数据包，不是已建立规范化关系表的数据库。

```text
/data/xyj/shengao/OpenReview/
├── train.jsonl              # 原始训练记录，每行一篇论文
├── train_clean.jsonl        # 部分 train 的句子索引与派生意见视图
├── test.jsonl               # 独立 ID 集合，每个会议年 300 篇
├── MD.tar.xz                # 压缩资产，本次未解压或全列内容
├── PDF.tar.xz               # 压缩资产，本次未解压或全列内容
└── home/hexuan/AIReviewBenchmark/
    └── train/MD/<会议年_资产标识>/
        ├── md_content.md
        ├── md_content_no_appendix.md
        ├── content_list.json
        └── images/*.jpg
```

展开树只有 `train/MD`。`MD_path` 相对 `home/hexuan/AIReviewBenchmark` 指向一个目录，`PDF_path` 指向 PDF 文件；不能直接相对顶层 OpenReview 拼接，也不能把路径中的 `train/` 当作逻辑数据分区。test 的首条论文 `ryxB0Rtxx` 同样引用 `train/MD/ICLR2017_ryxB0Rtxx`。

```mermaid
flowchart TD
    FILE[JSONL 文件] --> LINE[每行一个论文记录]
    LINE --> CONTENT[content：标题、摘要、作者元数据、venue 等]
    LINE --> THREADS[reviews：讨论线程列表]
    THREADS --> POSTS[每线程包含若干 speaker + payload 消息]
    POSTS --> SCORE[scores：Reviewer 评分，若存在]
    POSTS --> BODY[value：review / strengths / weaknesses / questions 等]
    LINE --> META[metareview：独立 PC / AC 等综合意见]
    LINE --> PATH[MD_path / PDF_path]
    PATH --> ASSET[正文目录、结构 JSON 与图片]
    CLEAN[train_clean 派生层] --> SENT[sentence_texts：文本数组]
    CLEAN --> IDX[reviews 正文改为 sentence 索引]
    IDX --> SENT
    CLEAN --> DERIVED[parts / opinions / classify / 分类文本视图]
```

| 字段/位置 | 结构与实际含义 |
| --- | --- |
| `id`、`conference` | 论文/forum 标识与会议年；没有单独稳定的“年份表” |
| `content` | 标题、摘要、作者、paperhash、venue 等，具体键随年份变化；新格式部分字段需解包 `value` |
| `decision`、`tcdate` | 录用结果与原记录时间；不能混作 CoCo 分数或按时间戳推断会议年份 |
| `reviews[thread_index][message_index]` | `[speaker, payload]`，同一线程中会有 Reviewer 与 Author 交替发言 |
| `payload.scores` | 标准化键为 Confidence、Novelty、Overall、Presentation、Solid；可含 null，量表不能直接与 CoCo `Paper.` 比较 |
| `payload.value` | 文本字段字典，既可能是单一 `review/main_review`，也可能含 strengths、weaknesses、questions、limitations 等 |
| `payload.summary_of_the_paper` | 与正式候选关联的独立字段；原数据值单独保留，不把它当正文缺失时自动补写的内容 |
| `metareview` | 与 reviews 分开，部分 payload 字段又有 `{"value": text}` 嵌套，需要递归读取 |
| `MD_path/PDF_path/PDF_version_correct` | 原资产引用及版本标记；路径可能缺失，版本标记有 openreview、arxiv 或 False |
| `content_list.json` | 正文解析元素列表，抽样含 text/header/page_number/equation/image/table/list，以及 page_idx、bbox 等定位字段 |

该目录完整展开树只发现 `.md/.json/.jpg`，没有发现 SQLite、SQL、Parquet、DuckDB 等数据库文件或服务定义。没有检查外部数据库，也没有展开压缩包后再验证其内部结构。

## train_clean 派生层与原文保真

clean 的 34,848 篇与 raw train 对应记录的元数据、消息角色/评分/字段结构一致，完整 `metareview` 对象也全部一致。区别主要在 reviews 文本索引及额外派生字段：

| 派生字段 | 全量观察 |
| --- | --- |
| `sentence_texts` | 5,059,708 个字符串条目，reviews 文本索引均有效；无未引用条目 |
| `parts` | 2,175,095 个字符串，均能在相应 sentence_texts 中找到完全相同的字符串 |
| `opinions` | 1,793,917 组 parts 索引，索引范围合法 |
| `classify` | 与 opinions 组数逐篇一致，出现 24 种标签值，含 N/A 和五角色前缀的子类 |
| `opinions_md_by_category_dict` | 按分类组织的派生视图；分类的人工/模型来源未在本轮得到确认 |

将正文索引还原为句子并用空格连接，再折叠空白比较，17,920 篇的全部被比较正文一致，**16,928 篇仍存在差异**。逐字节字符串比较只有 2 篇全部相同；这不表示其余全文都错误，而是说明不能承诺清洗表示无损。已核对的一例是 raw 的 question 为 `-`，clean 索引列表为空。

因此人工记忆的事实源应保留 raw `train.jsonl` 中已准入 Reviewer 消息的原始字段；clean 可用于数据调查和辅助比对，不能直接把 `opinions/classify` 当作人工原始五角色标签，也不能默认用重建文本替代原文。

## 已展开论文正文覆盖

| JSONL 来源 | 论文记录 | 可映射到已展开 MD 目录 | 两种 Markdown 均非空的论文 ID | 已展开 PDF |
| --- | ---: | ---: | ---: | ---: |
| train | 45,470 | 35,235 | 26,451 | 0 |
| clean 子集 | 34,848 | 34,848 | 26,092 | 0 |
| test | 3,900 | 3,900 | 2,673 | 0 |

原始 train + test 有 29,124 个论文 ID 可映射到两种非空 Markdown。**这对应 29,123 个不同正文路径**：`i3e92uSZCp` 与 `DBbgasVgyQ` 共用 `ICLR2025_2406.06615v1`；这是另一个不能只按 ID 做去重的实例。

物理目录另行统计为 39,135 个论文目录，其中 29,132 个有三份正文/结构文件，9,985 个完全空目录，18 个只有空 images 目录。8 个目录的两份 Markdown 为零字节。物理非空正文目录为 29,124 个，其中 `ICLR2018_1710` 未被这三份 JSONL 的目录表引用，所以物理目录数量与唯一引用资产数量不能混用。

NeurIPS 2021–2024 的现有展开目录全部为空。ICLR 2025 也有空目录或无正文目录；详见资产表。所有 PDF 引用均未在已展开路径找到，压缩包是否包含对应 PDF 本轮没有检查。人工评审可用不代表论文正文或 PDF 同样可用。

| 顶层文件 | bytes |
| --- | ---: |
| `train.jsonl` | 1,714,924,112 |
| `train_clean.jsonl` | 2,006,369,025 |
| `test.jsonl` | 137,541,105 |
| `MD.tar.xz` | 31,716,139,388 |
| `PDF.tar.xz` | 139,466,991,732 |

原始 train 中 10,235 篇没有 MD/PDF 路径，另有 6,696 篇标记 `PDF_version_correct=arxiv`。test 中该标记为 arxiv 的有 821 篇。标记本身不能代替投稿版本与实际论文内容的一致性验证。

## 人工审稿建议的实际例子

[review-examples.json](review-examples.json) 为每个会议年份保留一条原始正式候选的字段短摘录和精确位置，覆盖上述 13 组。以下直接展示几个问题字段，正文未由 AI 改写；短摘录不等于完整评审。

| 论文 | 来源位置 | 人工问题或建议的原文摘录 |
| --- | --- | --- |
| Learning SO(3)-Invariant Correspondence via Point-wise Local Shape Transform，ICLR 2024，`zzv4Bf50RW` | train 第 14,973 行，`reviews[0][0].value.questions` | “The reason why other methods are much better than LSTNet under the setting of I/I should be clarified. Lack of limitations.” |
| Bayesian Policy Distillation via Offline RL for Lightweight and Fast Inference，ICLR 2025，`zz9jAssrwL` | train 第 22,077 行，`reviews[0][0].value.questions` | “Can you make the same ablation study as Fig. 5 with increasing network size for TD3+BC?” |
| NSNet，NeurIPS 2022，`f-FQE1fjPK` | test 第 3,097 行，`reviews[0][0].value.questions` | “Can NSNet be scalable to large SAT problems with thousands and millions of variables, such as the ones in SAT competitions?” |

NSNet 正是已发布实验案例涉及的论文。本地数据有 4 条带评分 Reviewer 候选、3 条其他 Reviewer 讨论、8 条 Author 回复、2 条 Meta 消息。4 条候选的原始 Overall 分别为 6、7、3、5，不能与 CoCo 的 `Paper.` 直接比较。完整原文和字段 SHA-256 保存于 [NSNet-human-reviews.json](NSNet-human-reviews.json)。

NSNet 来自 test，而且当前用于开发评价，因此这份样例仅用于本次调查，不作为新记忆构建语料。它说明“数据中已有人工意见”和“可以准入某次 build”需要分别判定。

## 与当前实验分区的交集

对照当前 manifest 的论文 ID、已记录版本 ID、解包后规范化标题；没有读取评价参考正文，也没有执行完整论文家族或全文哈希比对。

| 当前分区 | 分区论文 | 与 train 同 ID | 与 train 同规范化标题 | 与 test 同 ID |
| --- | ---: | ---: | ---: | ---: |
| paired/build | 125 | 0 | 10 | 125 |
| paired/static | 25 | 0 | 1 | 25 |
| paired/rotating | 125 | 0 | 8 | 125 |
| paired/sealed_test | 1,300 | 0 | 63 | 1,300 |
| pilot-0930/build | 4 | 0 | 1 | 4 |
| pilot-0930/static | 3 | 0 | 0 | 3 |
| pilot-0930/rotating | 5 | 0 | 0 | 5 |
| pilot-0930/sealed_test | 3 | 0 | 0 | 3 |

同标题命中可能是同一工作的其他 ID/版本，也可能是同名，需排查后决定；它不是已经完成的家族归并。clean 与 paired/sealed_test 的同标题命中是 58 篇，raw train 为 63 篇。

现有配对实验 build 125 篇也都出现在 OpenReview 的 test 文件中，说明源文件名与实验用途是两套概念。用户本轮已明确新人工语料只从 train 准入，因此不能原样复用现有 build 清单的人工评审；需要新语料清单、新去重和分区、新冻结身份。

历史暴露清单的 755 篇中，train exact ID 命中 275 篇、规范化标题命中 297 篇；test exact ID 命中 480 篇。相关历史暴露必须保留声明，不能把新语料组织实验称作首次未见泛化实验。

## 对拟修改的直接结论

1. 新事实源优先使用 raw train 的带评分 Reviewer 原始字段，不使用作者回复、讨论和 meta-review；先排除 test、当前评价论文和待排查版本。
2. 完整人工原文单独冻结保留，候选在此基础上执行可进化的确定性切分/组织。派生片段必须回链源字段与 span，不能只保留一次预切分结果。
3. 构建阶段禁止 AI 改写正文；检索后 AI 摘要已由用户允许。记忆原文与摘要产物分别保存。
4. 本轮补全方案已明确允许缺 Markdown 准入，采用无记忆/固定人工组织/同语料进化组织三组，并规划 40 篇离线验收和 125 篇 train 构建集。只完成配额和必要离线统计，尚无实际抽定名单、正式家族准入或真实构建回执；上面的数据规模不构成启动全量构建的许可。

以上是调查与设计结论，具体实施继续以 [修改方案](../../plans/2026-10-23-human-review-memory.md) 中的共识和待定项为准。
