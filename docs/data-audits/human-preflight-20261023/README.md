# human 来源正式准入证据索引

本轮审阅对象为 40 篇验收、125 篇 train 构建与全部 1,600 个已知评价 ID；不是四万篇之间的全局家族图。审阅者为 Codex 证据审阅，未伪装官方证明或人工签字。完整状态、方法边界和真实模型预检见[主回执](../../validation/human-preflight-20261023/README.md)。

- [正式准入汇总](source-admission-final-v1/source-admission-status.json)、[独立只读重验](source-admission-final-v1/read-only-recheck.json)：正常生产校验器重新核对完整 raw 文件及来源消息。
- [40 篇 corpus](source-admission-final-v1/acceptance-40-corpus.json)、[125 篇 corpus](source-admission-final-v1/build-125-corpus.json)：分别 144/470 条正式 Reviewer 候选，原文保持；summary 隔离，缺 note ID 保留本地派生身份。
- `source-admission-final-v1/` 下的正式名单、逐来源 `family-receipts/` 与 `review-support/` 绑定外部支持文件、来源/评价身份和具体理由。
- [11 项隔离决定](source-admission-replacements-v1/quarantine-decisions-v2.json)、[最终补选名单](replacement-sampling-v2/provisional-samples.json)：临时补选文件本身仍不表示准入，必须引用正式 corpus。来源目录中若存在不同阶段清单，以上正式回执为本轮最终来源身份。
- [35 篇内部家族审阅](source-admission-v1/evaluation-35-family-review.json)：595 对，另由实际 5/10/20 manifest 与外置 family-audit 绑定。

正式记录保留完整 raw train 字节 SHA、逐记录/消息/字段定位与哈希；家族证据包括版本、作者、摘要、标题、PDF 和资源链接以及具体近邻对照。低词法相似度或 ID 不同不能单独证明无家族冲突。官方只读 API 的 429 与网站验证限制已经留存，不据此编造官方 review note。

已隔离：1 个题目缩写不同但五作者及核心方法一致的实际同工作冲突；2 个 BibTeX 论坛 ID 异常；7 个未能排除实质延续的研究关系；1 个 Withdraw 身份无法识别。40/125 在已解析 paper/source/family/version/title 上互斥，并与全部保护评价范围隔离。任何新发现的版本或研究家族证据都应进入新准入版本，不能静默改写冻结 corpus。
