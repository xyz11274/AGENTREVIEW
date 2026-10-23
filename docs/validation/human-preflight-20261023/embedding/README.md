# 真实 embedding 有限预检：2 次功能观察，正式准入仍 pending

2026-10-23，复用已运行的 xyj 服务 `127.0.0.1:18100`，没有启动服务、加载新 GPU 模型或编码 125 篇语料。**本轮真实编码预算已用满：2 次请求，每次 1 个输入，0 次重试。**

| 请求 | 实际输入 | 服务 usage | 结果 |
| --- | --- | ---: | --- |
| document | 40 篇临时名单的 Hk8rlUqge；raw train 第 121 行、thread 2/message 0，`value.review[0:1024]` 原文 | 193 tokens | HTTP 200；4096 维、有限数值，L2=1.0000000448 |
| query | 明确的 `Instruct: ... / Query: ...` 检索查询，1 个输入 | 29 tokens | HTTP 200；4096 维、有限数值，L2=1.0000000751 |

合计实际输入 **222 tokens**。embedding 接口没有生成结束原因或推理 tokens；`embedding_finish_reason=null` 是接口形状，不是生成失败。没有费用账单；付费 API 金额和本地 GPU/资源折算均记 `unknown`，不把本地服务推成零成本。

document 的 raw 原文字段和记录哈希已核对。其家族准入尚未完成，明确 `source_admitted=false`，只用作已授权的单条编码预检，不能当作正式 corpus 准入。没有使用或复制评价集正文。

- [请求前预算及完整输入身份](request-ledger.json)，失败/中断也会消耗请求名额；不自动重试。
- [正文来源与原文区间](document-source.json)。独立 `summary` 没有进入输入。
- [正文原始 HTTP 响应](document-response.raw.json)、[查询原始 HTTP 响应](query-response.raw.json)，保留原始响应字节及其 SHA-256。
- [正文检查](document-result.json)、[查询检查](query-result.json)、[完整汇总](summary.json)。
- [调用前服务身份](health-before.json)、[调用后服务身份](health-after.json)、[模型列表](models.json)、[宿主与模型文件只读核验](host-model-observation.json)。

已观察身份为 Qwen/Qwen3-Embedding-8B，revision `1d8ad4ca9b3dd8059ad90a75d4983776a23d44af`，tokenizer SHA-256 `83cdf8c3a34f68862319cb1810ee7b1e2c0a44e0864ae930194ddb76bb7feb8d`，last-token pooling、FP32 L2 归一化，计算为 float16/cuda:0；服务上限为 2048 tokens，禁止截断。每次只有 1 个输入，未触及服务多输入批处理能力。health 的服务/模型身份在前后完全一致。真实响应分别等于本地精确 tokenizer 计数加 1 个终止 token（192+1、28+1）。

同一完整请求及观察身份写入独立、宿主 HMAC 认证的 **observation-only cache**，暖命中与新实例恢复均逐字相同，均 **0 次额外编码**。该缓存位于仓库外，密钥不入文档或 Git，缓存条目标记 `formal_eligible=false`，不能混入正式 human 向量缓存。超容量输入先由本地 tokenizer 加终止 token 上界判定并拒绝，**0 次网络编码请求**。

正式 embedding admission **仍 pending**：

1. 当前运行进程的 `serve_local_embedding.py` 源文件已不在磁盘；仅存的历史 pyc 使用旧 EOS 策略，不能冒充当前 terminal-v2 源码。
2. health 未暴露可独立核验的实际 attention/backend；不能从 Transformers 默认行为猜测。
3. 当前 formal `RemoteFP32Embedding` 是 FP32/多 lane 协议；现服务为 FP16 固定 GPU lane，不能把它填入旧 provider 或放宽现有校验器凑通过。本轮没有改正式 provider、没有伪造完整 `human_compute_identity`。

需要在后续授权窗口恢复可核验的当前服务源码，提供当前进程的 attention/backend、输入/终止 token 实现和单 lane 计算身份证据，再做明确的新 provider 适配及验收。**本轮不再有真实编码余额，不能靠第三次调用补证据。**

可复现脚本是 [preflight_human_embedding.py](../../../../deployment/preflight_human_embedding.py)。本轮账本已消费 2 个不同用途名额，重复使用相同输出目录会在 transport 前拒绝再次编码；不要改目录规避本轮预算。

新增脚本的离线负向/故障验证为 **9 passed**：[最终 JUnit](pytest-offline.xml)。覆盖容量上界、失败/中断名额不可重用、身份变化/损坏缓存、错误维度/非有限/归一化/usage、测试 HTTP 替身整条流程仅 2 次 transport，以及重跑不新增请求。这 9 项是测试替身验证，真实服务证据仅为上面的 2 份原始响应。[首次离线测试回执](pytest-offline-first.xml) 保留 1 处测试错误：误用了缓存 envelope 的字段名，修正测试定位后通过，未改缓存校验逻辑。
