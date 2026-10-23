# 40/125 篇临时抽样与原字段场景核查

状态：**`family_audit_pending`，`admitted=false`，不是正式 corpus，也不是已通过家族审计的实验清单。** 本轮仅运行离线字段检查和确定性抽样；没有 embedding、LLM、AI build、论文评审或 CoCo 调用。

实现入口为 [prepare_human_memory_samples.py](../../../../deployment/prepare_human_memory_samples.py)，核心为 [human_sampling.py](../../../../AgentReview/agentreview/research_v2/human_sampling.py)。

先不可变写出 [sampling-policy.json](sampling-policy.json)，冻结正文白名单、场景定义、优先级、覆盖下限、13 层配额、排序规则和输入文件哈希；随后才扫描原始 `train.jsonl` 的实际字段并抽样。没有先按 hash 抽完后人工替换。政策中的源码 SHA-256 对应本次生成时的实现身份；修改政策或实现后使用新的输出目录。

## 原字段核查

规划池复算为 44,770 篇、172,976 条带 scores Reviewer 候选、44,051 个已知身份/标题/资产代理组，与前轮可用性统计相同。扫描确认这批消息的 10 键正文白名单全部可读取，未知或空白名单正文造成的隔离消息为 0。

只检查 `payload.value` 的 review、main_review、strengths、weaknesses、questions、limitations、strength_and_weaknesses、strengths_and_weaknesses、clarity,_quality,_novelty_and_reproducibility、needs_ethics_review。独立 summary、Author、讨论和 meta-review 不参与特征。年份只决定分层，不充当单字段、多字段或 Unicode 等正文特征的代理。

| 场景，按此顺序处理 | 冻结下限（论文数） | 40 篇中的实测覆盖 |
| --- | ---: | ---: |
| 缺完整 Markdown：此前 stat 中两份文件至少一份非空条件不成立 | 10 | 13 |
| 至少一条正式候选只有一个非空白名单字段 | 6 | 15 |
| 至少一条正式候选有两个或更多非空白名单字段 | 6 | 25 |
| 原文字段实际含大于 127 的 Unicode codepoint | 8 | 30 |
| 按冻结空行分隔符划分后，有段落超过 1,024 codepoint | 8 | 28 |
| 原始字段首尾实际含空白 | 8 | 26 |
| 原始字段实际含冻结的空行分隔符 | 8 | 40 |

同一论文可以覆盖多个场景，场景数不能相加当作独立论文数。正文未被 strip、改写或摘要；strip 仅用于非空/边界特征判定。位置及字段 SHA-256 见名单中的 `observed_features.feature_witnesses`；正文保留在原 JSONL，附件不复制人工全文。池内逐篇特征及 canonical record hash 见 [pool-feature-statistics.json](pool-feature-statistics.json)。

## 冻结算法与临时名单

逐项处理上述场景的覆盖缺口。只在仍有该层配额、尚未选中其已知代理组、且实测满足当前场景的候选中选择：优先该场景初始支持比例最高的层，再按剩余配额降序和层名排序；层内取稳定 hash 最小者。每次选择同时更新全部场景覆盖。场景下限满足后，余下 40 配额按层内 hash 补齐。125 篇只按其分层 hash 选择，排除已被 40 篇占用的全部已知代理组；不足时失败，不人工换人补齐。

排序输入是 `seed + NUL + purpose + NUL + stratum + NUL + known_family_key + NUL + paper_id` 的 UTF-8 SHA-256，最后按 paper ID 解并列。`stratum` 为 `<conference>|<year>`，purpose 为 `offline_acceptance_40` 或 `train_build_125`。当前 known family key 只用于临时代理组去重；正式家族回执仍缺失，不能据此声称研究家族已完全互斥。

40 配额为 13 层各 3 篇、ICLR 2025 再 1 篇；125 为各 9 篇、ICLR 2021–2025 与 NeurIPS 2022–2024 各再 1 篇。

- [provisional-samples.json](provisional-samples.json)：40 篇对应 144 条候选，125 篇对应 467 条候选；含原文件行号、记录 hash、特征位置、选择原因和身份边界。
- [provisional-samples.csv](provisional-samples.csv)：同一批 165 篇的便捷视图，不是准入 manifest。
- [provisional-samples.schema.json](provisional-samples.schema.json)：只允许 pending/false 状态的样本结构说明；正式 corpus 使用独立协议与家族门。

两批 ID 与已知代理组均互斥；两批论文依然全部未准入。将来补齐研究家族证据后，冲突和替补必须按冻结规则重新记录，不能直接把此文件状态改成 admitted。

复现命令：

```bash
PYTHONPATH=AgentReview:deployment CUDA_VISIBLE_DEVICES='' \
  /data/xyj/envs/coco-original/bin/python -s -B \
  deployment/prepare_human_memory_samples.py \
  --output-root docs/data-audits/openreview-20261023/human-memory-provisional-v1
```

同目录只允许字节相同的重放；来源、实现或政策变化时使用新目录。CSV 是 JSON 名单的派生视图；实际样本选择仅由政策与离线模块执行。
