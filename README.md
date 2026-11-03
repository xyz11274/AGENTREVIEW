# AgentReview 1030

当前正式路径使用**人工评审原文记忆、规则组织和共享组织程序自进化**。五个固定角色 `QUAL / CLAR / SIGN / ORIG / POL` 独立检索记忆，Meta 汇总完整 Final Review，官方 CoCo 流程评分。可演化范围是 `KnowledgeBase.organize`；原文、reader、角色职责和评价条件保持冻结。

人工审阅请从以下文档开始：

- [最新源码架构说明](docs/ARCHITECTURE_1030.md)：入口、目录、调用链、数据与模型身份、演化、恢复、评分以及逐层审查顺序。
- [2026-11-03 清理与根因修复说明](docs/CLEANUP_1030_20261103.md)：具体更新、归档范围、验证证据和遗留限制。
- [领域术语](CONTEXT.md)：人工原文记忆、候选、冻结、配对对照和评价边界。

## 当前入口

从仓库根目录执行，运行环境示例为本机已有的 Python：

```bash
/data/xyj/envs/coco-original/bin/python -s -B deployment/run_human_smallflow_1030.py --help
/data/xyj/envs/coco-original/bin/python -s -B deployment/run_human_smallflow_1030.py status
```

`status` 仅读取本地配置与状态。默认配置是 [study.pending.json](config/1030-human-smallflow/study.pending.json)，包含待填写预算，不能当作已经验收或正在运行的实验。`prepare` 只生成 pending 协议；`freeze` 会检查真实 token 校准、远端身份和 CoCo；`run` 会发起真实请求。需要运行时，使用显式填写的 `--study` 配置，按架构文档的准备与冻结步骤执行。

三个随机 seed 是 `0 / 1000 / 2000`，每次搜索允许 3 个新候选尝试；数据规模为 125 篇来源论文、470 条人工来源、5 篇 static、10 篇 rotating、20 篇最终评价。全部搜索冻结后才进行最终评价。当前设计保留历史暴露标注，不宣称严格未见测试或统计显著收益。

## 目录导航

| 路径 | 用途 |
|---|---|
| `AgentReview/agentreview/research_v2/` | 人工来源验证、组织与检索、五角色审稿、Meta、共享演化、CoCo 交接和回执 |
| `AgentReview/agentreview/reviewer_runtime/` | 候选程序隔离执行与受限工具 |
| `AgentReview/tests/` | 离线契约、恢复、数据隔离和真实子进程入口测试 |
| `config/1030-human-smallflow/` | 当前 study、模型及 embedding 模板；私有 `*.local.json` 被忽略 |
| `deployment/remote_1030/` | 远端单 lane embedding 和 CoCo 部署工具 |
| `data/` | 冻结论文、来源语料、分区和溯源；部分本地大数据不随 Git 分发 |
| `docs/data-audits/`、`docs/validation/` | 当前冻结输入仍引用的来源与准入证据；不作为实验完成报告 |
| `artifacts/` | 新运行输出；本次只保留当前输入依赖的历史校准文件 |

部分文件仍使用 `0930` 名称，因为当前路径或离线契约测试继续调用它们。旧配置是兼容材料，当前 1030 入口见上文。已归档的旧运行记录及恢复账本不代表当前运行状态。

## 环境与验证

依赖见 [requirements-runtime.txt](AgentReview/requirements-runtime.txt)，测试工具见 [requirements-optional.txt](AgentReview/requirements-optional.txt)。本地 `.env` 和私有配置不纳入 Git。生成与 Judge 的模型、URL、环境变量名由显式配置提供；Split/Classify 保留官方实现和权重身份，Judge 沿用已授权的 DeepSeek 替换。

```bash
/data/xyj/envs/coco-original/bin/python -m pytest -q
PYTHONPATH=AgentReview /data/xyj/envs/coco-original/bin/python -m agentreview.research_v2 --help
```

离线测试通过只说明实现与测试契约一致。本次清理没有启动实验、请求真实模型或操作模型服务；真实验收与实验收益需要另有完整回执。源码身份已更新，旧 frozen 协议不能直接用于恢复当前版本。
