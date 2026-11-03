# AgentReview Python 运行包

当前正式路径为人工评审原文记忆与共享组织程序演化。入口与验证命令见[仓库 README](../README.md)，完整调用链见[架构说明](../docs/ARCHITECTURE_1030.md)。

| 路径 | 职责 |
|---|---|
| `agentreview/research_v2/` | 冻结数据与来源、人工记忆、五角色与 Meta、演化、评分及回执 |
| `agentreview/reviewer_runtime/` | 候选程序隔离运行与受限工具 |
| `agentreview/reviewer_identity.py` | 固定五角色和 Meta 生成契约 |
| `memory_evolution/embedding_adapter.py` | 完整输入 embedding 与缓存 |
| `tests/` | 离线契约与生产子进程入口回归 |

1030 编排入口为根目录的 `deployment/run_human_smallflow_1030.py`。底层包命令为 `PYTHONPATH=AgentReview python -m agentreview.research_v2 --help`，在仓库根目录运行。
