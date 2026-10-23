# Human runtime、缓存及配平审计

2026-10-23。本报告范围为 `human_memory_runtime.py`、`human_token_matching.py`、`human_comparison.py` 及其测试。所有编码器、tokenizer 和输入正文均为明确的 offline fixture；本轮未调用真实 embedding、审稿、M★ 或 CoCo。以下“已修复”只指已复现的问题及本报告覆盖的契约，不代表不存在其他漏洞。

## 已复现并修复

| ID / 位置 | 触发与影响 | 复现 | 根因修复 | 验证 |
| --- | --- | --- | --- | --- |
| R01 `ImmutableHumanVectors` | 同时修改磁盘 vector 与其自报 SHA，可被当作正确向量复用 | `test_self_hashed_cache_forgery_does_not_become_a_cache_hit` 修复前 DID NOT RAISE | 宿主私有 0600 密钥签署完整缓存记录；校验 HMAC、实际输入 UTF-8 身份、字节数、实际 token、完整 compute 身份、向量哈希；旧无认证缓存拒绝，不迁移 | 对共改内容及自报哈希的负向测试通过 |
| R02 `restore_human_snapshot` | 改 item_id、角色列表和 plan/self hash，恢复仍接受 | `test_snapshot_item_ids_are_recomputed_not_trusted` 修复前 DID NOT RAISE | 每条 item_id 从可信来源及规范 span 重新计算，重复 ID、混合维度、无效 token 计数、reader/compute 绑定不一致均拒绝；生产必须另有外部冻结 snapshot_id | 伪造 ID 及原有身份/破损快照测试通过 |
| R03 `HumanMemoryReader` | 重新建立同论文、角色、候选的 reader 可重复 query，累计预算被重置 | 新 HostReadLedger 测试修复前无此能力 | 宿主持有 scope ledger；一次 claim 在查询前原子持久化，scope 绑定 corpus、候选、snapshot、角色和论文；仅精确同 query 的 complete 原文回执可以重放，不再编码/检索/扩展；不同 query、未完成或失败 claim 明确报错 | 跨实例、跨进程对象恢复、未完成操作、篡改 ledger 负向测试通过 |
| R04 缓存路径与并发 | root 被 symlink 重定向；缓存、lock 或密钥可指向其他文件；初始化并发可读到未完成密钥 | symlink root 修复前 DID NOT RAISE；新增并发测试暴露密钥创建窗口 | canonical 非 symlink root；O_NOFOLLOW/O_NONBLOCK、宿主所有者/目录不可组写/常规文件及硬链接数检查；初始化锁、每 key flock；原子发布并 fsync 目录、认证后才读取；不读取临时文件 | 16 个并发任务仅实际编码 1 次；symlink、故障注入和中断发布测试通过 |
| R05 `_vector` / encode | finite 元素平方和溢出到 inf，造成无意义 cosine；编码过程中设备/身份漂移没有再次核验 | `test_vector_overflow_is_not_valid_cosine_input` 修复前 DID NOT RAISE | 正范数同时要求有限；实际编码前后核对完整 compute 身份及已验证状态；若声明维度则逐次核对；materializer 拒绝候选自带 vector/content_tokens | 溢出、维度、计算身份漂移、容量测试通过 |
| R06 `expand_hit` | 只限制最终 render，工具 expand 先返回 2600 字正文，即已超过 2048 累计返回预算 | `test_tool_expansion_cannot_expose_more_than_total_memory_budget` 修复前返回 3114 个 fixture tokens | 逐次扩展按来源区间合并并计入同一正文+标签+包装预算；超额只返回无正文、明确 `budget_denied` 记录，不扩大邻接，不伪装故障；最终可为 `budget_zero` | 超长命中、邻接固定上限、合并重叠、最终空预算回退测试通过 |
| R07 `validate_human_comparison_record` | 共同修改 matched 正文和 record hash 可被接受；match 内层 receipt 未重验 | 新比较负向测试修复前 DID NOT RAISE | 校验内外身份、合法原文连续前缀、冻结 renderer 投影、前后文本/span、非记忆请求不变、实际配额的算术、上下文与固定输出容量、identical-input 标记；重放可额外接外部 record ID 与两个 token counter 实际重计 | 重写原文、token receipt 修改、改变 tokenizer、外部 ID 不符均拒绝 |
| R08 `HostReadLedger` | 有效签名的 POL 记录复制到 QUAL 的文件名，认证本身成功，缺 scope 检查 | 新重定位测试初次 DID NOT RAISE | 认证后同时核对记录 scope 与查找 key；签名记录不可跨 scope 搬运 | 跨角色合法签名记录重定位测试通过 |

| R09 持久化计算身份 | `embedding_identity` 混入 `api_key` 会原样写入 bundle | `test_runtime_identities_never_persist_credential_fields` 修复前 DID NOT RAISE | 在编码/落盘之前递归拒绝 credential、API key、authorization、password 等字段；异常不打印值，program/tokenizer 身份同样检查 | 秘钥哨兵负向测试确认零编码、无 JSON 产物 |

## 进一步约束

- 正式 human materializer 不允许用省略值补 reader 参数：五个冻结限制必须显式存在。真实 embedding 必须完成实际运行身份校验；普通对象缺少 `human_runtime_verified=True` 不能充当已核实的正式 provider。
- 实际 embedding 输入在每次编码及缓存命中前审计，包括模型最终输入形式。1024 codepoint 仍只是规则初切位置，不能替代 token 容量；超限报错，不 truncate。测试刻意采用每字符两个 embedding tokens。
- 原文 renderer 明确标记历史材料是非可信参考数据，不执行其内嵌工具/策略/泄密指令；对当前论文的批评仍须核对当前论文证据。提示约束并非真实模型抵抗提示注入的实证。
- 比较的候选边界集确定、有界，不假设 BPE 单调性。最多 20 个非重叠片段及 262144 个原文 codepoint 的输入边界为资源上限，超限明确失败；候选边界数量另按固定 2097152 codepoint 的前缀搜索工作额度缩减并记入回执，不以最终成绩调节。不会压缩论文或填充记忆。前后内容与 token 均保留。
- 全评价分母保留。table 另列有效的非零且非 identical-input pair 数；零/相同输入有明确 evidence_state，不把退化对算作有效组织差异。未偷偷设置按最终成绩调参的阈值。
- 来源 agent 提供的 `VerifiedCorpus` 可传入 materializer/restore/reader，验证后只用宿主私有副本；普通 dict 不享受免核验缓存。对象建立后的 raw 数据变化不修改此被冻结来源对象；新构建必须重做文件内容身份核验。

## 检查范围内未发现问题

本组测试覆盖了同角色只允许一次 query、跨候选/角色/论文及伪造 handle 拒绝、entry handle 不可再用作 anchor、邻接不递归、重叠区间合并、不改变原文、单角色空库、全空候选拒绝、查询维度不同与缓存损坏报错。它们均未触发额外的未关闭缺陷。该结论限于被冻结的宿主 reader，不能推广到可任意执行 Python 的候选 reader；本轮运行链路不向候选暴露该对象或完整 corpus。

## 离线回执

命令：

```bash
PYTHONPATH=AgentReview:deployment /data/xyj/envs/coco-original/bin/python -m pytest \
  AgentReview/tests/test_human_memory_runtime.py \
  AgentReview/tests/test_human_runtime_hardening.py \
  AgentReview/tests/test_human_comparison.py \
  AgentReview/tests/test_human_token_matching.py -q --disable-warnings
```

本组当前版本：**45 passed**。初始负向组修复前为 6 failed / 1 passed；其后累计工具暴露、合法签名重定位及比较正文篡改均先复现失败再修复。最终全仓/共用能力测试以主报告最后运行的回执为准；不能把分批结果相加。

## 仍缺真实证据及信任边界

1. 真实 embedding：需固定模型/版本/tokenizer、实际输入格式、pooling、normalize、dtype、设备 lane、runtime、attention、batch 与容量；最小验证为同一短原文一次构建编码、同一查询一次编码、暖缓存重放零编码，再用一个超限输入确认编码前拒绝。费用与实际请求数由真实 provider 记账。本轮为零真实调用。
2. 真实 chat token 计量与服务端 usage 校准：正式入口必须已有外部核实身份，不能把 local estimate 当确认。最小验证为一对 F/E 完整请求的 token 物化；如需服务端 usage，需另行授权对应审稿调用，并确认相同固定输出额度。
3. 真实模型提示注入抵抗、历史缺陷不迁移到新论文：本轮仅落实数据隔离和提示契约，尚无真实 40 篇验收。
4. HMAC 密钥、ledger 根和冻结协议的信任根属于宿主，不能挂载给候选或写进日志、配置、Git。此方案不声称防御同 UID 宿主账户已被攻破；若密钥丢失或记录不完整，明确失败，不能清空 ledger 当作一次新查询。跨 scope 精确回放需要原已认证 complete 记录。
5. 比较回执不能只凭自哈希当正式信任根。生产接线必须绑定外部冻结文件 SHA/record ID，并在 dispatch 前用核实的计量器重计最终请求。缺计量时保持阻止正式运行，不能把 fixture counter 或旧评分塞入正式回执。

本组还按 human-only 验收目标替换了 `test_research_v2_shared_memory_contract.py`、`test_research_v2_memory_resume.py`、`test_memory_feedback_budget.py`、`test_model_capacity_generation.py` 中的旧 AI 构建成功用例：现测试旧入口明确拒绝、同 human 来源 F/N 角色策略与 S2 不变、只读恢复、编码故障不回退、评价反馈不入正文、固定审稿输出额度及通用容量算术。此四文件离线运行 **27 passed**，不与主报告分批重复计数。

另外迁移 `test_research_v2_review_preparation.py` 和 `test_research_v2_complete_paper.py`：固定 plan 的 S2/selected_id 修改明确拒绝；当前论文 S2 不混入其他论文；原始 prompt 恢复、输入/池/包装漂移失败；历史兼容开关拒绝；完整长论文和 appendix 不裁剪。两文件 **12 passed，2 subtests passed**。历史解析/容量公共能力保留，旧任意修改 `plan_review` 的成功用例不再是目标。
