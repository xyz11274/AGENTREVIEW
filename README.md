# AgentReview 1030

2026-10-29 12:07 已启动人工原文记忆小规模全流程：125 篇/470 条来源、5/10/20 评价、三个随机 seed。入口与实测校准见[启动记录](docs/HUMAN_SMALLFLOW_1030_LAUNCH_20261029.md)，当前阶段与后续跨 seed 结果见[实时进度与结果](artifacts/human-smallflow-1030-20261029/monitoring/进度与结果.md)。下文保留各历史日期的基线说明。

当前记忆库构建仅支持**人工评审原文＋规则组织（human）**。正式入口拒绝旧 AI 构建、缺失来源模式和旧快照，历史数据与结果保留追溯。最新准备版本为 [human 5/10/20 pending 配置](AgentReview/configs/human_memory_experiment.preflight-20261023.pending.json)，状态及证据见[正式来源准入与有限真实预检](docs/validation/human-preflight-20261023/README.md)。40/125 来源已准入，40 篇原文契约采用明确测试编码器；真实 embedding 仅完成 2 条功能观察，5 次生成预检均因订阅错误失败，因此仍不能正式启动。下文按日期保留的历史配置和实验结果不表示当前旧方法可启动。

AgentReview 使用五个固定审稿角色、共享记忆程序和 CoCo 评分完成离线自进化实验。当前代码采用方舟 API 生成评审和反思程序，M★ 负责记忆程序进化，CoCo 负责最终评审评分。

**2026-10-23 源码架构已更新**：[当前架构与验证边界](docs/ARCHITECTURE_0930.md)。主线是一个共享候选池、同一 MemoryProgram、五份独立角色记忆、Meta 最终评审和完整 CoCo 回执。执行层支持显式选择 v3，将审稿与评分通过有界持久队列解耦，配合跨进程请求限流、远程 FP32 Embedding 与固定身份的 CPU 回退。吞吐配置仍有资源与完整链路验收缺口，不能视作已完成正式实验；本次只更新代码、测试和文档，没有启动模型服务。

2026-10-19 新增[实验汇报与证据入口](docs/experiment-sharing/README.md)：包含 2026-10-09 小流程的中文汇报、算法流程、真实论文案例、逐篇结果与图表，并将原先忽略的核心实验文本按原 `artifacts/` 路径发布。该小流程已完成，但仅有 3 篇最终测试论文且保留历史暴露，冻结 Champion 未超过最佳初始记忆策略。后文按日期记录的运行状态属于历史说明；本次整理未启动服务或重跑实验。

历史运行记录（2026-09-30 17:10）：当时继续 15 篇、五轮小规模实验，CoCo 与实验由 systemd 托管，恢复先重评 9 个有效比较组，再继续第 4、5 轮。[config/active-pilot.json](config/active-pilot.json) 仍选择这份流式恢复协议。历史状态见 [pilot-state.json](artifacts/pilot-0930-streaming-resume/pilot-state.json)，结果见[自进化逐轮报告](artifacts/pilot-0930-streaming-resume/report/自进化逐轮报告.md)，耗时见[流程耗时报告](artifacts/pilot-0930-streaming-resume/report/流程耗时报告.md)。原检查点与评分保存在 `artifacts/pilot-0930-local/`。详情见[流式 API 与流程耗时](docs/STREAMING_TIMING_0930.md)。这些记录不表示服务当前在线。

## 架构

```mermaid
flowchart TD
    P[active-pilot 选择协议与输出目录] --> L[PilotRun 生命周期]
    L --> E[SharedEvolution 候选池和谱系]
    E --> B[APISharedBackend 实验阶段]
    B --> M[MemoryProgram 构建五份角色记忆]
    M --> R[五角色审稿与 Meta 汇总]
    R --> C[官方 CoCo Split Classify Judge]
    C --> E
    E --> F[MstarReflection 反思和验证]
    F --> A[顺序应用程序差异]
    A --> S[固定策略检查与隔离沙箱]
    S --> M
    L --> D[逐轮代码差异和配对评分报告]
```

| 位置 | 职责 |
|---|---|
| `deployment/pilot_0930.py` | 显式协议与目录、预检、运行状态、中断处理和报告调度 |
| `deployment/pilot_data.py` | 可复现的数据选取、论文家族隔离和完整正文复制 |
| `AgentReview/agentreview/research_v2/shared_evolution.py` | 父代选择、候选池、轮次、失败归因与冻结 |
| `AgentReview/agentreview/research_v2/shared_experiment.py` | 记忆、审稿、评分与反思阶段的具体实现 |
| `AgentReview/agentreview/research_v2/mstar_adapter.py` | 显式反思、验证与过程记录；human 由候选账本独立限制修复，关闭内部隐式 compile-fix |
| `AgentReview/agentreview/research_v2/mstar_prompts.py` | 当前宿主接口与肯定式任务说明 |
| `AgentReview/agentreview/research_v2/program_patch.py` | 单个虚拟程序的顺序、原子差异应用 |
| `AgentReview/agentreview/reviewer_runtime/` | 隔离沙箱、记忆工具和执行预算 |
| `AgentReview/agentreview/research_v2/development_coco*.py` | 官方 CoCo 调用与评分回执 |
| `AgentReview/agentreview/research_v2/paper_pipeline.py` | v3 可选的持久化交接、独立审稿/评分 worker 与完整队列恢复 |
| `AgentReview/agentreview/research_v2/request_admission.py` | 同 endpoint 跨进程总请求限流与预算内等待 |
| `AgentReview/agentreview/research_v2/embedding_remote.py` | 远程 FP32 编码、CPU/GPU 计算身份与不可变向量缓存 |
| `deployment/evolution_round_report.py` | 实际候选源码、验证过程和逐篇配对效果 |

完整调用链、输入输出、v3 配置与历史根因修复见 [架构说明](docs/ARCHITECTURE_0930.md)。

## 当前入口

在仓库根目录执行：

```bash
/data/xyj/envs/coco-original/bin/python deployment/pilot_0930.py status
/data/xyj/envs/coco-original/bin/python deployment/pilot_0930.py validate
/data/xyj/envs/coco-original/bin/python deployment/pilot_0930.py report
```

`status` 读取选择目录的状态并核对进程身份；`validate` 核对源码身份、数据、原 CoCo 配置与冻结协议；`report` 整理已保存结果。默认选择的历史产物目录为 `artifacts/pilot-0930-streaming-resume/`。旧协议绑定旧源码，最新源码运行前需准备与当前实现一致的新冻结协议。

`check` 检查实际服务与凭据，`run` 执行显式选择的冻结协议。新版本预检入口为：

```bash
bash deployment/run_pilot_0930.sh validate
```

后台运行模板为 [deployment/systemd/agentreview-0930-pilot.service](deployment/systemd/agentreview-0930-pilot.service)。历史日志通过 `journalctl --user -u agentreview-0930-pilot.service` 查看。操作说明与结果位置见 [小规模运行说明](docs/PILOT_0930.md)；当前服务状态需单独查询，本次未操作服务。

## 模型与评分

评审、记忆归纳、反思、Meta 和 Judge 使用协议中冻结的 `deepseek-v4.1-flash` API。反思与 Judge 开启 high reasoning。密钥从 `ARK_API_KEY` 环境变量读取；现有启动脚本加载用户私有环境文件。

Split/Classify 使用作者发布的专用 Qwen3-8B 权重；历史本机部署配置为 Split 使用 GPU 0、1，Classify 使用 GPU 2、3，v3 工程档位另见 `config/0930-throughput-v3/`。CoCo 直接调用独立官方 checkout `2580687ee5d4ad2ac4b9730afb8f1dfda22e40db` 的提示、解析和评分函数。Judge 按既有授权由 GPT-5-Mini 替换为 DeepSeek，因此结果身份为 **CoCo 指标与 DeepSeek Judge**。Embedding 默认沿用 CPU Qwen3-Embedding-8B，也支持协议显式选择远程 FP32 服务；部署与验收限制见架构说明。

完整输入与模型容量共同决定请求的输出 token 预算。记忆按完整条目选择，宿主记录实际 token 用量与选择轨迹。

## 验证与历史记录

```bash
PYTHONPATH=AgentReview:deployment /data/xyj/envs/coco-original/bin/python -m pytest -q AgentReview/tests
/data/xyj/envs/coco-original/bin/python deployment/api_budget_audit.py
```

依赖集中在 [AgentReview/requirements-runtime.txt](AgentReview/requirements-runtime.txt)，其中程序差异引擎为 `codex-apply-patch==0.4.0`。CoCo serving 环境采用独立依赖配置。

2026-09-30 的验证与修复前源码归档位于 [metadata/architecture-0930](metadata/architecture-0930)。旧配置、失败账本、审稿文本和评分按原身份保存在各自目录。`config/active-pilot.json` 是默认部署入口的选择文件，也可显式指定协议与输出目录；`docs/adr/` 和按日期命名的修复文档记录历史设计与验证。
