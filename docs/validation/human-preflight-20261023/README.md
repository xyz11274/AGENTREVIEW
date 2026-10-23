# human 正式来源准入与有限真实预检

2026-10-23，基于 `62e1b0de`；本目录区分正式来源证据、真实服务观察和测试编码器契约验证。只维护 human 原文＋规则组织构建链路。没有启动 M★ 搜索、N/F/E 正式审稿或 CoCo。

## 来源与样本

[正式来源回执](../../data-audits/human-preflight-20261023/source-admission-final-v1/source-admission-status.json)通过生产 `make_corpus/verify_corpus`，不是修改临时清单的 admitted 标记。40 篇包含 144 条准入评审，125 篇包含 470 条；分别冻结为独立 corpus。完整消息保留，summary 隔离；缺官方 note ID 使用明确本地派生身份。

对全部 1,600 个已知评价 ID 进行版本、标题、作者、摘要和资产关联筛查及具体关系审阅；165 篇内部和新 35 篇评价分区也完成审阅。11 篇隔离（1 个实际同工作冲突，10 个未解决关系或来源问题），按先场景后分层哈希的冻结规则两轮补选。审阅者为 Codex 证据审阅，未伪装成人工签字或官方全量版本证明；官方 OpenReview API 的 429 证据保留在来源目录。

新评价准备规模为 static 5、rotating 10、final 20，共 35 篇：[分区与资产回执](../../../data/human-preflight-20261023/preparation-receipt.json)。125 是构建论文数，40 是文本契约验收数，两者均不计作效果评价规模。家族核验及来源范围见来源回执，不从历史 1300 篇预算继承规模。

分区 manifest 创建时保留了 `family_evidence_pending` 状态，随后完成的[独立家族回执](../../data-audits/human-preflight-20261023/source-admission-v1/evaluation-35-family-review.json)与[分区家族绑定](../../../data/human-preflight-20261023/family-audit.json)补齐了该证据。没有重写 manifest，以免破坏已冻结的来源/评价 hash。

## 40 篇原文验收与 125 篇规模

[正式原文验收](offline/admitted-originals-v3/admitted-original-40-text-contract.json)：40 篇、144 条 Review 形成 1,162 个合法 span，全局原文字段覆盖 100%。默认 top-20 读取执行 40 次，五角色各 8 次，均有非空结果；原文一致、邻接≤512、最终记忆≤2048、禁止重复 query、跨角色/论文/过期 handle、递归扩展和损坏恢复检查通过。实际读取使用与正式来源分离的 **TEST_ONLY 编码器影子快照**，不能进入正式向量缓存。总耗时 415.63 秒，其中读取和边界 412.53 秒；这不是语义召回或模型抗注入验收，读取仍较慢。

[125 篇固定组织计划](offline/build-plan-v1/train_build_125-plan.json)：470 条 Review、3,900 个合法 span，**S=3,503 个唯一 UTF-8 编码输入**，原文 1,112,138 codepoints，两次独立物化计划字节一致。没有全量 embedding。

[实际 Qwen tokenizer 容量离线核查](offline/build-plan-v1/observed-qwen-input-capacity-v2.json)：3,503 个输入基础 token 合计 233,080，加观察服务的逐输入终止 token 上界后为 236,583，最大 310，超过 2,048 的输入为 0。此项仅 tokenization，真实编码请求为 0；服务完整输入/attention 身份仍未准入，不能把这个 sizing 当成正式 embedding 通过。

## 非评价材料配平

[7 个合成场景](offline/synthetic-matching-v1/summary.json)使用生产配平器与本地固定 tokenizer，完整保存前后文本、token、归零原因及相同输入标记。5/7 非零（71.43%），3/7 最终输入相同（42.86%，包括两个预设空库 pair），4/7 为非零且不同输入；两次归零均来自预设的单方/双方空角色，没有非空配平失败。

这些是合成契约场景比例，**不是开发集或最终评价集的非零率估计**；API token 校准仍失败，所以也不能据此宣称服务端严格 token 相等。没有读取最终分数调规则。完整代码工作集、归零和一致性边界另由最终回归覆盖。

## 真实请求账本

| 类型 | 实际发送 | 实际观察 | 证据与边界 |
| --- | ---: | --- | --- |
| embedding | **2**，每次 1 输入，重试 0 | HTTP 200；4096 维、有限、L2≈1；正文 193＋查询 29＝222 tokens | [原始响应、身份和缓存检查](embedding/README.md)；当前服务源码/attention 缺证，formal admission pending |
| 生成计量及注入预检 | **5**，不同 purpose，重试 0 | 全部 HTTP 400 InvalidSubscription；没有 completion、usage 或 finish_reason | [调用前计划](generation/plan.json)、[实际结果](generation/summary.json)、[派生失败证据](generation-derived-v2/README.md) |

生成请求的本地输入合计 12,615 tokens；每请求输出上限 512。服务没有返回 usage，所以真实计费 token 与费用均 **unknown**，`known=0` 不是零消耗证明。原始 SDK 错误诊断与 request ID 已保存；当时没有单独捕获 HTTP 错误响应原始字节，派生文档明确说明此限制，不把重建载荷冒充原始响应。

5 次额度已耗尽，任何恢复都不得继续发送。本轮没有改用其他端点，也没有第三次 embedding。正常/恶意参考两次请求都被订阅错误挡住，因此没有抗注入观察，不能称通过。

API 文档说明此 DeepSeek 版本的 `max_tokens` 包含回答和推理用量；usage 中 reasoning_tokens 是 completion 的明细，不能重复相加。此为[官方文档依据及本轮未验证边界](api-contract-evidence.json)，没有真实有效响应证明本轮计数器或 4096/8192 的充分性。

另发现原 max_memory 请求独立 memory block 是 2048，而完整 chat 相对空记忆差值是 **2049**；原请求失败证据保留，不宣称满足双重预算。未来预检生成器已修为同时检查两个上限，没有重发，也没有修改正式实验口径。

## 本轮修复与回归入口

- 独立 Specialist/Meta/反思输出额度；审稿固定 4096/8192，反思额度尚未批准则保持 pending。完整请求不足时失败，不压论文、不降输出。
- 候选修复与整轮修复分账：3 个新候选尝试，失败消耗尝试；每候选最多 1 次修复，整轮 0；M★ 内部隐式 compile-fix 关闭，由唯一候选账本管理。
- 每逻辑请求最多 2 次实际发送，仅临时错误允许重试；截断/确定性错误不靠重发替换结果，未知中断不得自动重发。
- 真实文本读取发现逐字符 BPE 与邻接并集重复编码；改为同一有限边界集合的批量精确计数及有界内存缓存，不假设 BPE 单调，不改变邻接或注入预算。
- 预检入口校验实际 payload、完整 chat 输入、输出和累计额度，冻结计划；已有执行只读恢复。失败采集保留状态、身份和有界流，未通过校准的候选不能发布 verified admission。

[首次整合回归](pytest-integration-first.xml)：587 passed、113 subtests passed、3 failed。三处失败是旧测试仍期望截断重试或候选修复扣整轮池；按本轮明确语义迁移，并保留原回执。

**最终版本：[607 passed、113 subtests passed、0 failed，115.28 秒](pytest-final.xml)。** 有 3 条测试进程在多线程进程中使用 fork 的 Python deprecation warnings，未隐去。覆盖 human 来源、组织、读取/恢复、预算/修复/重试，以及共用五角色、Meta、M★、CoCo 语义与恢复；模型和 CoCo 测试仍是替身，没有新增真实请求。

[最终源码和 23 项主回执 SHA-256](summary.json)绑定本轮结果；[凭据检查](artifact-security-check.json)在交付文件中未发现已配置真实凭据值或运行私钥，仅保留两个空协调 lock 文件。这个检查不等于穷尽所有可能的秘密或漏洞。

复现（仓库根目录；会重写指定的 JUnit 输出，历史回执复现时应另选新路径）：

```bash
PYTHONPATH=AgentReview:deployment CUDA_VISIBLE_DEVICES='' RAYON_NUM_THREADS=4 \
  /data/xyj/envs/coco-original/bin/python -s -B -m pytest AgentReview/tests -q \
  --junitxml=/tmp/human-preflight-reproduction.xml
```

## 正式配置和前瞻预算

[新 pending 配置](../../../AgentReview/configs/human_memory_experiment.preflight-20261023.pending.json)绑定正式 corpus、5/10/20 分区、seed、外置家族审阅及各项预检证据。[只读加载检查](configuration-readiness.json)确认入口拒绝 pending；入口要求完整冻结协议，未生成可启动版本。

用户参数映射为 `evolution.attempts=3`、`failure_policy.candidate_repairs=1`、`round_repairs=0`、`request_attempts=2`、`output_budgets.specialist=4096/meta=8192`；失败消耗尝试，每候选修复不是新增尝试。反思独立额度未批准，保留 null，不能借用 API 最大输出能力冒充预算。

[预算与调用链](offline/experiment-budget.json)：基础 115 次 paper-review（初始 F/N static 10、三个候选 static 15、父代 rotating 30、final N/F/E 60），每次 5 Specialist＋1 Meta，共 690 个生成逻辑请求。候选修复最坏再做 15 次 paper-review，审稿合计上界 780，再加最多 6 个反思/代码修复请求＝**786 个逻辑请求、至多 1,572 次发送，不含 CoCo**。审稿输出额度上界为 7,454,720 tokens（含最多两次发送）；并不表示实际会用满或已授权启动。

固定组冷编码为 S=3503；E 的各次组织输入和 query 编码单列，不能把所有 E 都按同一个 S 推算。CoCo Split/Classify/Judge 调用量依实际意见与参考对数而定，完整模型/运行身份和预算仍待冻结；完整输入量、反思输出及金额为 unknown，不以历史价格补造总费用。

## 启动结论

**仍不可正式启动。** 来源准入通过不等于模型、计量或效果通过。缺有效生成订阅下的三例完整 chat 校准与两例注入观察、正式 embedding 计算身份、static/rotating 15 个真实 S2 查询、反思独立额度，以及 CoCo 模型/运行身份与完整预算闭环。final20 的 S2 已离线核验，但公开补取请求返回 429 后停止，未伪造其他 15 个空结果。真实模型调用余额已耗尽，本轮停止，不启动完整实验或推送。
