# 正式来源的离线文本验收、计划规模与预算

本目录没有真实 embedding、生成、M★ 搜索或 CoCo 请求。正式来源准入由[来源回执](../../../data-audits/human-preflight-20261023/source-admission-final-v1/source-admission-status.json)单独证明；本目录以生产来源验证器重新核验正式 corpus，随后执行规则组织、原文 span 和本地读取契约。读取中的向量明确为 `TEST_ONLY_OFFLINE_ENCODER`，另建只能测试使用的影子快照，生产 materializer 不接受把测试向量写进正式 corpus 的索引。

## 40 篇真实原文契约

[完整验收回执](admitted-originals-v3/admitted-original-40-text-contract.json)、[组织计划与覆盖](admitted-originals-v3/offline_acceptance_40-plan.json)、[最终汇总](admitted-originals-v3/summary.json)。

- 40 篇、144 条正式 Review，335,719 个准入字符；规则 seed 产生 1,162 个合法 span，1,052 个唯一正文编码输入。字符区间并集覆盖率和完整评审覆盖率均为 100%。正文由宿主按原文坐标回填，没有生成式改写。
- 每条 Review 在真实隔离子进程中组织两次并核对确定性。40 次读取使用完整固定 `read(top20)`，在五角色间轮换，各 8 次；当前论文 ID 与查询均为非评价合成标识，未生成任何审稿。每篇的全部来源 Review 都经过组织检查，读取从完整 40 篇索引查询，不把它表述为该篇必然命中自身来源。
- 40 次读取都得到非空原文；所有输出 span 与完整原字段一致，邻接并集不超过 512 tokens，记忆块不超过 2,048 tokens。五角色索引条目分别为 QUAL 1,062、CLAR 1,062、SIGN 1,062、ORIG 1,062、POL 1,158。
- 真实原文上的跨角色、跨论文、过期会话 handle、递归邻接和损坏快照检查均拒绝。读取使用恢复后的宿主快照，不恢复候选内部状态。更广的候选隔离、全空、非法来源、并发和故障场景见本轮完整回归，不能把这里的 40 次读取称为完整安全证明。
- 测试编码器处理 1,093 个输入：1,052 个唯一正文、40 个合成查询、1 个边界查询。真实模型编码为 0，生成为 0。该计数不能作为真实服务调用回执。

真实文本 materialize/读取/边界阶段 **415.63 秒**，其中读取及边界 **412.53 秒**；完整脚本包括两组来源验证、双次 organize、两组计划统计和合成配平，共 **603.18 秒**。精确 BPE 邻接仍有显著离线成本，不能仅凭局部性能测试称其已足够快。固定边界、128/512/2,048 限制和默认 top20 均未为提速改变。早先未完成的性能诊断保留[摘要](aborted-attempts.json)，现场目录和认证缓存均移到仓库外，不计作验收成功。

## 125 篇组织计划与实际输入容量

[正式 125 计划](admitted-originals-v3/train_build_125-plan.json)使用同一固定 seed，125 篇、470 条 Review、1,112,138 个准入 codepoints，产生 3,900 个合法 span。全部正文覆盖率为 100%；五角色条目为 QUAL 3,558、CLAR 3,558、SIGN 3,552、ORIG 3,556、POL 3,872。多角色副本不重复计算覆盖，跨角色复制倍数为 4.9671。

实际原文 UTF-8 输入去重后 **S=3,503**，总 1,107,216 bytes。独立的第二次 125 物化结果与主脚本计划字节完全相同，副本在 [build-plan-v1](build-plan-v1/train_build_125-plan.json)。这不是未来 E 候选的固定 S；每个候选改变切分、选择或路由后都必须重新组织和统计。

[实际 Qwen tokenizer 容量回执](build-plan-v1/observed-qwen-input-capacity-v2.json)逐一读取所有 S 个原文输入，验证本地 tokenizer SHA-256 `83cdf8c3…feb8d` 与服务观察一致。按观察到的服务格式，`add_special_tokens=False` 的精确 token 数再加最多 1 个 terminal token：

| 指标 | 结果 |
| --- | ---: |
| 原始 tokenizer tokens 合计 | 233,080 |
| 计入 terminal 的总上界 | 236,583 |
| 最小 / 中位 / p95 / 最大 | 2 / 51 / 199 / 310 |
| ≤256 / 257—512 tokens | 3,492 / 11 |
| 超过观察容量 2,048 | 0 |
| 真实编码 / 网络 / 截断 | 0 / 0 / 0 |

这里使用实际 embedding tokenizer，未将 1,024 字符或 DeepSeek tokens 当作其容量。结果只证明这些正文输入符合观察到的服务格式容量；当前服务的可执行源、attention/backend、正式 provider 身份仍有独立缺口，不能据此正式准入计算身份。查询输入格式和未来候选的容量仍需按实际请求逐项检查。

## 严格配平的非评价观察

[7 个合成场景汇总](synthetic-matching-v1/summary.json)及目录下每条匹配回执保存完整配平前后原文、messages、实际本地 BPE tokens、边界集合和归零原因。没有最终评价材料、成绩或真实生成。

| 场景 | 相等实际 chat 差值 t | 相同最终输入 |
| --- | ---: | --- |
| 相同记忆 | 96 | 是 |
| 不同检查建议 | 97 | 否 |
| 单方空 | 0 | 是 |
| 双方空 | 0 | 是 |
| Unicode | 161 | 否 |
| 长短不等 | 513 | 否 |
| BPE 边界 | 192 | 否 |

非零率 5/7（71.43%），相同输入率 3/7（42.86%），有效非零且非相同输入 4/7。两个零配额都是预先设置的空角色场景，原因是 `one_or_both_roles_have_no_usable_memory`；非空场景没有配平失败。两组实际 token 必须相等，未填充文本、改写或依据成绩调整。这个小型边界集不是实际 F/E 供给分布，不能据此预测最终实验非零率。服务端计量校准请求全部失败，当前结果仍只属于本地 tokenizer 契约观察。

## 新实验配置与预算

[新 pending 配置](../../../../AgentReview/configs/human_memory_experiment.preflight-20261023.pending.json)、[预算 JSON](experiment-budget.json)。125 仅为构建论文数；实际评价名单为 static 5、rotating 10、final 20，共 35 篇，另有 40 篇文本验收来源。新分区按预先冻结哈希选择，没有沿用历史 1,300 篇评价规模或按成绩选样本。

| 阶段 | paper-review 次数 | Specialist / Meta 逻辑请求 |
| --- | ---: | ---: |
| 初始 F、N 各 static 5 | 10 | 50 / 10 |
| 3 个新候选各 static 5 | 15 | 75 / 15 |
| 每次提案前 parent rotating 10 | 30 | 150 / 30 |
| 最终 N/F/E 各 20 | 60 | 300 / 60 |
| 合计，不含候选代码修复重做 | 115 | 575 / 115 |
| 候选修复后最坏额外重做 | ≤15 | ≤75 / ≤15 |

最多 3 个新候选，不含 seed；失败消耗尝试。每候选最多 1 次代码修复，额外模型调用单独计入，整体修复/重跑 0。M★ 内部不再隐藏追加 3 次 compile-fix；共享候选账本拥有唯一修复额度。请求最多 2 次实际发送，仅暂时性故障可以重试；确定性错误及未知发送结果的中断均不自动重发。新的失败账本身份拒绝恢复旧的混合计数语义。

Specialist 固定 4,096、Meta 固定 8,192，保持模型完整 capability 身份，不能以剩余 context 缩减输出。候选局部重做的保守上界为 650 个 Specialist、130 个 Meta，加最多 6 个 M★ 提案/修复逻辑请求；排除 CoCo 后总计 ≤786 个逻辑请求、≤1,572 次实际发送。审稿输出 token 上界（计入两次发送）为 **7,454,720**，另加尚未冻结额度的 M★ 输出和依赖实际观点数量的 CoCo。

CoCo 官方每次输出上限仍为 Split 32,768、Classify 12,288、Judge 32,768；没有更改算法、提示、解析或评分。其总调用量取决于真实生成观点与匹配结果，当前仍为 unknown。反思独立输出额度、完整请求总输入、所有单价和总金额也尚未具备完整冻结证据，费用写 unknown。不能用 API 最大输出能力冒充 M★ 已批准额度，不能将此预算报告表述为启动授权。

本轮配置仍 pending：真实 API 5 次均因订阅错误失败，无 usage/推理用量校准和注入结果；embedding 正式计算身份未关闭；static/rotating 的准确 S2 目标记录仍缺；M★ 反思输出额度和正式 CoCo 身份/总预算仍待补齐。已闭合的来源和原文契约不会因此退回临时 admitted 标记，但也不能代替这些运行前条件。

复现完整原文验收（约 10 分钟、0 模型请求；输出必须使用新目录）：

```bash
PYTHONPATH=AgentReview:deployment CUDA_VISIBLE_DEVICES='' \
RAYON_NUM_THREADS=4 TOKENIZERS_PARALLELISM=true \
/data/xyj/envs/coco-original/bin/python -s -B \
deployment/prepare_human_preflight_offline.py \
  --acceptance-corpus docs/data-audits/human-preflight-20261023/source-admission-final-v1/acceptance-40-corpus.json \
  --build-corpus docs/data-audits/human-preflight-20261023/source-admission-final-v1/build-125-corpus.json \
  --output-root /new/output/directory
```
