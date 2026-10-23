# AgentReview 实验汇报与证据入口

整理日期：2026-10-19。主要实验：`smallflow-0930-20261009-v2`，执行于 2026-10-09。

**已完成一次共享记忆程序自进化的小规模完整流程；开发集上的晋升，没有转化为相对初始记忆策略的最终测试提升。** 本目录提供可直接用于汇报的中文说明、真实案例、图表和原始评分依据。

## 从哪里开始

| 需要完成的工作 | 阅读入口 |
| --- | --- |
| 理解 2026-10-23 最新源码架构、v3 执行层与验收限制 | [当前架构说明](../ARCHITECTURE_0930.md) |
| 准备导师汇报、理解当前进展与问题 | [AgentReview记忆自进化_实验汇报.md](AgentReview记忆自进化_实验汇报.md) |
| 理解算法接口、调用链、数据边界 | [算法流程与源码对应.md](算法流程与源码对应.md) |
| 看候选如何变化，以及真实论文上发生了什么 | [真实案例与实验结果.md](真实案例与实验结果.md) |
| 逐轮看一个案例的实际调用、提示词原文和修改细节 | [NSNet案例_三轮调用与提示词变更详解.md](NSNet案例_三轮调用与提示词变更详解.md) |
| 让 GPT 根据证据生成讲稿、PPT 或配图说明 | [网页端汇报提示词.md](网页端汇报提示词.md) |
| 读取可计算的小表，而不遍历原始请求目录 | [逐篇分数 CSV](evidence/per-paper-scores.csv)、[重算结果 JSON](evidence/recomputed-results.json) |
| 核对发布范围和文件身份 | [数据发布说明.md](数据发布说明.md)、[发布摘要](evidence/publication-summary.json)、[文件清单](evidence/publication-manifest.jsonl) |

## 两张可直接插入汇报的图

![八个历史标签的冻结后测试结果](figures/final-paper-scores.png)

![开发集分数与冻结后测试分数](figures/development-vs-heldout.png)

图片同时提供 [最终结果 SVG](figures/final-paper-scores.svg) 和 [开发集与测试集 SVG](figures/development-vs-heldout.svg)。重绘脚本：[plot_results.py](figures/plot_results.py)。

## 核心原始证据

原始文件按仓库中的 `artifacts/` 路径发布，正文未改写；其中历史绝对路径也保持原样。换机器阅读时，把 `/data/xyj/shengao/AgentReview_0930/` 替换为当前仓库根目录即可定位。

| 问题 | 原始依据 |
| --- | --- |
| 实际使用什么协议？ | [protocol.frozen.json](../../artifacts/smallflow-0930-20261009-v2/protocol.frozen.json) |
| 是否完成？ | [pilot-state.json](../../artifacts/smallflow-0930-20261009-v2/pilot-state.json)、[completion-check.json](../../artifacts/smallflow-0930-20261009-v2/completion-check.json) |
| 搜索经历了哪些候选？ | [search.json](../../artifacts/smallflow-0930-20261009-v2/search/search.json)、[逐轮报告](../../artifacts/smallflow-0930-20261009-v2/report/自进化逐轮报告.md) |
| 第 2 轮到底改了什么？ | [候选程序](../../artifacts/smallflow-0930-20261009-v2/search/proposals/a2-e0/program.py)、[程序差异](../../artifacts/smallflow-0930-20261009-v2/report/round-diffs/round-02.diff)、[反思输入](../../artifacts/smallflow-0930-20261009-v2/search/proposals/a2-e0/reflection-input.json) |
| 最终选了谁，何时停止学习？ | [winner.json](../../artifacts/smallflow-0930-20261009-v2/search/winner.json) |
| 最终有哪些对照？ | [final-test.json](../../artifacts/smallflow-0930-20261009-v2/final/final-test.json)、[配对汇总](../../artifacts/smallflow-0930-20261009-v2/report/paired-summary.json) |
| 为什么这样计分？ | [CoCo 指标报告](../../artifacts/smallflow-0930-20261009-v2/report/coco-metrics/README.md)、[Champion 的完整 assessment](../../artifacts/smallflow-0930-20261009-v2/final/assessments/e0/champion/r0/coco/assessment.json) |
| 跑了多久？ | [phase-timings.json](../../artifacts/smallflow-0930-20261009-v2/phase-timings.json)、[流程耗时报告](../../artifacts/smallflow-0930-20261009-v2/report/流程耗时报告.md) |
| 当时运行的源码是什么？ | [code-freeze.json](../../artifacts/smallflow-0930-20261009-v2/code-freeze.json)、[冻结源码目录](../../artifacts/smallflow-0930-20261009-v2/frozen-code) |

阅读历史产物时，`complete` 只说明对应小流程或回执完成。它不等于正式大规模实验完成，也不说明 2026-10-19 的模型服务仍在运行。
