# 1030 人工记忆实验：本轮部署与启动回执

> 此文记录早期部署准备阶段。2026-10-29 12:07 已启动正式流程，当前状态见[启动记录](HUMAN_SMALLFLOW_1030_LAUNCH_20261029.md)及[实时进度与结果](../artifacts/human-smallflow-1030-20261029/monitoring/进度与结果.md)。

日期：2026-10-29（Asia/Shanghai）。代码基线为 `1030@c0119422c4bf9ac23c3aa6035bd981772759fa75`，本轮修改保存在当前工作区，尚未提交或推送。

**远端服务部署与有限真实检查已完成；正式人工记忆效果实验尚未开始。** 用户要求 API 配置保留占位符并自行填写，当前没有可用生成订阅，也没有通过的真实 chat token 校准。没有新的人工记忆收益或各 seed 分数。

## 已实际完成

| 项目 | 本轮证据 |
| --- | --- |
| 数据闭包 | 1030 本地 125 篇来源、470 条人工评审；Static 5、Rotating 10、Final 20；生产 `make_corpus/load_verified_corpus` 通过，5743 处文件绑定核对 |
| 初始组织方法 | `human-rule-field-paragraph-v1`；宿主物化人工原文 spans，构建和读取均无 LLM 摘要 |
| 三次搜索准备 | 随机 seed 0/1000/2000，各 3 个新候选尝试；均生成 pending 协议，尚未运行 |
| 远端部署 | `xyj@10.249.45.139`，目录 `/data0/xyj/shengao/AgentReview_1030_runtime`；复用远端已有模型权重和环境 |
| CoCo 服务身份 | Split/Classify 模型全部文件实测 SHA-256；独立 watcher、实际进程参数、UID 和两个精确 SSH 隧道校验通过 |
| CoCo 推理连通性 | 两服务均真实返回 HTTP 200 生成响应；仅合成材料和 32-token 上限，`finish_reason=length`，不作为完整审稿、官方解析或评分验收 |
| Embedding | 固定 GPU 1、FP32、SDPA、batch 1、last-token pooling、4096 维；冻结完整模型目录、实际 Pooling 配置、源码、依赖、GPU UUID 和向量缓存身份 |
| Embedding 实测 | 27-token 文本、19-token 查询、1843-token 容量边界均返回有限归一向量；1844-token 输入在编码前拒绝；暖缓存复用未新增编码 |
| 方舟可用性 | 按用户要求沿用现配置，本轮 1 次真实请求返回 HTTP 400 `InvalidSubscription`；立即停止其余 4 个 purpose，重试 0，无有效 completion 或 usage |
| 最终回归 | 当前代码完整测试 **659 passed、113 subtests passed、0 failed**，耗时 118.37 秒；保留 3 条多线程进程使用 fork 的 deprecation warnings |

本轮本地没有部署 GPU 模型。远端部署只使用本次分配的 GPU 1、3、4，没有停止其他用户的进程。原 CoCo 提示、解析、缺项恢复、分类及评分没有修改；正式 Judge 配置将明确记录 DeepSeek 替代身份。

## 当前服务与连接

| 服务 | 远端 GPU | 远端 user unit | 本机隧道地址 |
| --- | ---: | --- | --- |
| Qwen3-Embedding-8B | 1 | `agentreview-1030-embedding-v2.service` | `http://127.0.0.1:18310` |
| 原版 CoCo Split | 3 | `agentreview-1030-coco-split-v2.service` | `http://127.0.0.1:15301/v1` |
| 原版 CoCo Classify | 4 | `agentreview-1030-coco-classify.service` | `http://127.0.0.1:15302/v1` |
| CoCo 模型 watcher | 无 | `agentreview-1030-coco-model-guard-20261029.service` | 远端私有 Unix socket |

服务只监听远端 loopback，通过已有已核实 SSH 主机密钥访问。部署服务为 user transient units，本次会话后保持运行；机器重启后的自动拉起尚未配置，不能把模板视为已安装的开机服务。

首次 Split 启动因原模型声明的上下文上限拒绝 65536，补入已有部署采用的显式 YaRN 兼容设置后成功。首次 embedding 打包遗漏包初始化依赖，补齐当前源码包后成功。两次失败与实际成功 unit 名分开记录；没有通过修改上游 CoCo 算法绕过问题。

## 你需要填写的文件

1. [model.local.json](../config/1030-human-smallflow/model.local.json)：填写 `base_url`，核对显式模型参数。自进化模型已固定为 `deepseek-v4.1-flash`。
2. 仓库根目录 `.env`：只在 `ARK_API_KEY=` 后填写真实 key。文件权限为 600，已被 Git 忽略，JSON 和文档中没有真实 key。
3. [study.local.json](../config/1030-human-smallflow/study.local.json)：填写独立反思输出额度、cloud/local HTTP 尝试上限、总运行时限与单请求时限。HTTP 计数覆盖生成/CoCo；embedding 请求独立记录，但同样受全局运行截止时间约束。

模型身份、CoCo 隧道、远端 GPU 与 embedding 指纹已现场记录，无需自行猜测或填写。新的有效 API 仍须完成三场景 token 校准；校准成功前不能把 pending 改成 frozen。

当前实验采用全组一致的 **S2 off** 条件，避免把缺失的历史抓取伪造为成功空结果。沿用已有评价论文并标注历史暴露，因此属于小规模诊断，不声称完全未见测试或统计显著性。

填完后的准备、校准、冻结、运行和状态命令见[运行手册](HUMAN_SMALLFLOW_1030_RUNBOOK.md)。人工原文如何构建、各 seed 为什么不同、如何比较 N/F/E，见[构建方法与 seed 说明](HUMAN_MEMORY_METHOD_AND_SEEDS_1030.md)。

## 可追溯产物

- [本地数据闭包回执](../data/human-smallflow-1030-20261029/receipt.json)
- [本轮方舟失败回执](../artifacts/human-smallflow-1030-20261029/api-preflight/summary.json)
- [远端 CoCo 身份就绪回执](../artifacts/human-smallflow-1030-20261029/remote-coco/readiness.json)
- [Embedding 实测身份](../config/1030-human-smallflow/embedding.identity.json)
- [真实服务有限检查](../artifacts/human-smallflow-1030-20261029/service-smoke/summary.json)
- [远端部署状态快照](../artifacts/human-smallflow-1030-20261029/remote-deployment-status.txt)
- [本轮配置就绪状态](../artifacts/human-smallflow-1030-20261029/readiness.json)
- [最终回归回执](../artifacts/human-smallflow-1030-20261029/pytest-final.xml)

上述本地配置、运行产物与数据闭包部分被 Git 忽略，仅代表当前工作区可访问，不表示已经发布到远端。服务响应、离线测试与数据一致性检查均不能替代完整 N/F/E 审稿和 CoCo 评分结果。
