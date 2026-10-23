# 来源、家族与抽样根因审计

2026-10-23。代码修复和 raw 元数据核对均为离线操作，无模型调用。正式来源准入数仍为零。

| ID / 位置 | 触发、影响及复现 | 修复 | 验证及边界 |
| --- | --- | --- | --- |
| SRC-01 `human_review_source._receipt` | evidence 只验证任意文件存在与自报 SHA，内容不需要证明 family/eval；可伪造 passed | 结构化 `human-family-evidence-v2`，绑定 raw 定位/record hash/论文身份/资产和全部三评价 inventory；重新读取清单、重算保护身份并查冲突，支持材料也需绑定 | `test_human_admission_security.py` 拒绝仅自报哈希、未解决关系、fixture support、source/evaluation 改动。手工家族核验的科学完整性仍需可信宿主审阅 |
| SRC-02 raw 来源 | basename=train.jsonl 不足以区别复制的 test 或 clean | 原始来源根由宿主常量固定，候选/receipt 不能给自己选择信任根；逐行位置、文件完整 SHA、canonical record、原消息与正式候选完整性都核验 | 伪造根/改名 test/clean/正文重写拒绝；真实 raw 字节 hash 与既有审计相同 |
| SRC-03 论文身份与 note | venue/forum/资产与 source 字段可能共改自哈希；官方 note 缺失可被冒称已核实 | 将字段与实际 raw 记录及 family 支持证据核对；note 缺失显式本地内容派生身份，不能伪造 official verified | source/note 元数据篡改拒绝；缺 Markdown 只记 missing/unresolved，未因此排除 |
| SRC-04 `human_sampling.build_planning_pool` | 只按 static/rotating/sealed_test 后缀识别保护分区，漏掉未知命名与原始评价库存 | 未明确属于 build/history 的库存默认评价保护；兼容已有 ID 清单，连接 title/version/论文资产，扩展全部已知评价清单 | 新池多排除 152 篇/555 候选。共享 CoCo 参考文件不是论文资产，避免误把整组论文连接为一个家族 |
| SRC-05 corpus 重复验证 | 每次读取/restore 全扫 1.7GB raw，随论文×角色增长 | 完整验证后建立不可序列化的递归不可变 VerifiedCorpus，运行内显式传递；新 load 重新核验原始字节，不用 path/mtime 缓存 | raw 同 mtime 改动仍拒绝；20 线程复用同一宿主对象不重扫；真实扫描及合成复用计时单列 |
| SRC-06 40/125 状态 | 代理家族互斥容易被误称正式家族完成，旧抽样可能含扩展评价关联 | 重算新池、记录所有关联排除、保留旧名单；冲突替补按冻结场景→层内哈希规则；状态永远 pending 而非 corpus | 本次选中 165 个 ID 恰未冲突，0 替补；611 条真实消息定位和字段核对通过，但 165 篇全部 family_admitted=false |

实现：`human_review_source.py`、`human_sampling.py`、`deployment/prepare_human_memory_samples.py`、`deployment/audit_human_memory_sources.py`。完整测试以主报告最终统一回执为准。

source evidence 的信任根是宿主冻结协议、真实 raw 字节与外部支持材料，而不是候选声明。此代码不能凭本地结构推导所有科研家族，不能补造缺失官方 note；因此真实名单仍阻止正式构建。统计回执见主报告链接。
