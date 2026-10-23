# 五次真实生成失败的补充证据及预检边界修复

本目录是**离线派生证据**。没有新增真实请求，没有改写 [原冻结 plan、spent 和 outcome](../generation/plan.json)。[原文件 SHA-256](original-artifacts-unchanged.json) 证明原始回执字节保持不变。

原轮次已发送 **5/5 次真实生成请求**，分别为 empty_memory、max_memory、long_paper、reference_normal、reference_adversarial；是五个不同 purpose，**0 次重试**。五次保存的 SDK diagnostic 都包含 `Error code: 400` 和 `InvalidSubscription`，并说明 AgentPlan 订阅不可用。服务端 request ID 从保存的 diagnostic 中提取，见 [结构化派生证据](failure-evidence.json)。

这些历史失败没有捕获原始 HTTP error body，五个 `raw-stream.jsonl` 都是空文件。**本目录不是重新生成的 raw HTTP 响应**，不能由 diagnostic 重建 provider 原始字节。没有 usage、实际完成模型身份、结束原因或生成文本，所以不能宣称 API 计量已校准或提示注入对照已完成。

冻结请求的本地输入预留合计 **12,615 tokens**，每次 payload 输出上限 512；实际 API 输入、完成和推理 tokens 都是 `unknown`，费用也是 `unknown`。原 summary 的 known 值 0 仅表示没有已知 usage，不等于实际用量或费用为 0。5 个 slot 均已消费，本轮剩余真实生成名额为 0。

原 `calibration-candidate.json` 曾自报 `status=verified`，但 `cases=[]`，原 `calibration-validation.json` 明确 failed，**从未正式准入**。原文件保留供追溯；新脚本公开候选始终写 `candidate_pending_validation`，只有完整 proposal 经过未修改的严格 validator 后，才发布独立 `calibration-admitted.json` 和 verified binding。候选自报字段不能替代 validation 结果。

补充发现：原 max_memory 文本独立计数为 2048，但完整 chat 相对 empty_memory 的本地差值为 **2154−105=2049**。历史失败请求不改、不重发，也不标记为满足记忆预算。未来 generator 已在冻结的有限原文前缀集合内同时检查文本计数和完整 chat 差值均不超过 2048；这只修正后续预检构造，不调整正式实验口径或任何评价成绩。

已完成的代码修复：

- 对实际要发送的 payload 重建并逐字段校验，重新计数完整 messages；自报输入量、外层 max_tokens 或哈希不足以放行。固定输出 512 和完整模型容量同时预检，拒绝未审核参数、输出别名及 messages 漂移。
- 计划及 reserve 返回值深拷贝；每次 reserve 检查冻结磁盘 plan、spent 请求身份、序号与累计预算。
- 发现既有执行/slot 时，恢复直接返回只读结果，不加载凭据、不构造 SDK、不续发剩余 purpose。针对真实历史目录执行的 [离线恢复检查](restore-check.json) 显示新增网络/生成请求均为 0，凭据加载和 SDK 构造均为 0。
- 后续 SDK 失败会保存结构化 HTTP status、request ID、允许的响应头和脱敏 SDK body。SDK 确实暴露原始 body 字节且不需脱敏时才保存 raw；需脱敏、过大或不可取时明确标记 redacted/absent，不伪装原始响应。请求头和 Authorization 不写入失败产物。
- 单次 streaming 复用宿主绝对 wall deadline，最多 4096 个 chunk、2 MiB 的 SDK 解码 trace；去除无用的无限 chunk 列表，不允许持续流重置读超时造成无限运行。
- usage 缺失、模型/结束原因/输入计量不符、输出额度越界均保留失败状态；缺证据不能发表 verified calibration。

[最终定向离线回归](../pytest-request-boundaries-final-v2.xml)：**36 passed**，包括 27 个生成预算/恢复/失败采集/校准/流边界用例和 9 个 embedding 预检用例。HTTP/SDK 测试均使用显式替身；测试形状通过不是新增真实模型证据。[最终代码和测试 SHA-256](code-and-test-binding-v2.json) 绑定该回执对应的实现；此前 34 项回执和绑定保留为阶段记录。

仍需后续单独授权窗口：先解决订阅及可用模型身份，再重新计划计量和两次提示注入观察；不能在本轮原目录或新目录中规避已消费的 5 次上限。当前正式 token admission 仍 failed/pending，提示注入抵抗与推理用量口径仍无真实完成回执。
