# 错误诊断和固定输出根因审计

2026-10-23。测试全为本地替身，无真实 API 调用。

| ID / 位置 | 触发与影响、复现 | 修复及验证 |
| --- | --- | --- |
| D-01 `experiment_requests/failure_policy` | SDK exception 包含环境 API key、Bearer/Basic 或嵌套 credential 字段，原先直接写 JSON | 新 `redact_errors` 只在错误边界清理实际秘密值和敏感字段；SDK 错误、failure record、嵌套 JSON repr、重试记录测试通过 |
| D-02 `execution_telemetry` 与流水线错误 | 即使请求层清理，span/RequestTrace 的 cause chain 或 pipeline failure 仍可再次写原异常 | span、RequestTrace、paper pipeline 及共享/评分错误诊断接线；cause-chain 与实际环境值哨兵测试通过。正常人工原文和成功 review 完整保留 |
| D-03 `llm/experiment_requests` | max_tokens 大于剩余容量，Specialist/Meta 自动降额，或缓存恢复绕过新容量 | 新 strict output 仅对 Specialist/Meta 固定额度；dispatch 和 replay 前都拒绝缩额。直接客户端、持久客户端、精确边界和伪造降低额度缓存测试通过 |
| D-04 通用能力边界 | 将取消 AI build 误扩展为禁用所有模型，或全局 redaction 改写正文 | M★、CoCo 与通用容量工具保留；原始成功输出不清理、不截断。`test_generic_tool_output_capacity_still_uses_remaining_context` 与 `test_successful_raw_model_output_is_not_redacted` 验证 |

最小复现测试为 `test_human_diagnostics_output_hardening.py`。初轮 8 failed / 2 passed，其后回归以主报告统一结果为准。错误分类使用原异常，脱敏只作用于持久化诊断；不改变原 CoCo 评分、提示或补救语义。

没有扫描、打印或保存真实密钥。宿主认证密钥文件也不进入配置、日志或 Git；本报告不声称覆盖宿主账户已失陷后攻击者直接读取内存/文件的情况。
