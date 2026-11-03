# 1030 人工评审记忆小规模全流程

本轮目的是比较人工评审原文记忆与仅改组织规则的自进化收益。当前已准备独立数据闭包与运行入口；必须以本轮真实服务、API校准、冻结协议和最终评分回执判断进度。历史 `InvalidSubscription`、测试编码器通过及服务 health 通过均不能证明人工记忆有效。

**2026-10-29 12:07 本轮正式流程已启动，当前进度见[后台进度与结果](../artifacts/human-smallflow-1030-20261029/monitoring/进度与结果.md)。** 校准、冻结与启动记录见[本轮启动记录](HUMAN_SMALLFLOW_1030_LAUNCH_20261029.md)，早期部署准备快照见[部署回执](HUMAN_SMALLFLOW_1030_STATUS_20261029.md)。当前 [model.local.json](../config/1030-human-smallflow/model.local.json)、[study.local.json](../config/1030-human-smallflow/study.local.json) 和仓库根目录 `.env` 已配置；这些本地文件均被 Git 忽略。

## 数据、构建与对照

本地数据闭包位于 `data/human-smallflow-1030-20261029/receipt.json`：记忆原料为 OpenReview 原始 train 中 125 篇论文的 470 条带 scores 的 Reviewer 评审；static 5 篇用于候选选择，rotating 10 篇用于反思反馈，final 20 篇在所有搜索冻结后评价。原始人工评审、准入证据和四分区保持校验绑定；本轮没有改换评估论文。历史暴露明确标注，因此结果属于已有 cohort 的小规模诊断。

构建时原文只按 source/field/Unicode span 引用。主机验证候选组织计划，再从被冻结的人工原文物化正文与五角色索引，不由候选或 LLM重写正文。查询、读库、审稿人身份、Meta 和 CoCo 条件固定。每个候选重新组织同一完整原料，向量缓存只复用相同输入和相同实际计算身份。正式主实验禁用构建与读库 LLM摘要。

最终三组为 N（无记忆）、F_matched（固定人工规则）、E_matched（开发阶段选择的进化规则）。F/E 按论文与角色预先匹配记忆 token，且全部匹配对在开始 final 生成前冻结。比较 F−N 观察固定人工记忆相对无记忆的变化，E−F 观察组织规则进化的增量，E−N 观察整个方法相对无记忆的变化。小样本结果不等于统计显著性或大规模泛化结论；本设计没有同时运行 AI 原料记忆对照，因此不能据此声称人工原料优于 AI 原料。

S2 在所有组显式关闭；这是本轮一致实验条件，缺失历史抓取没有被伪造成空抓取成功。人工记忆 reader 固定 top20、最多 2048 token、前后各 128 token、邻接最多 512 token。输出 Specialist 4096、Meta 8192；反思输出预算由用户在配置中单独填写。

## 两种 seed

当前方法只注册一个初始程序 `human-rule-field-paragraph-v1`：按字段、段落、关键词确定角色和连续原文区间。旧 `vector_search/llm_summarizer/experience_learner` 不属于当前可运行人工主实验。

搜索随机 seed 为 0、1000、2000，它们运行同一方法和同一数据，各新增 3 个候选尝试。seed 改变随机父代选择、rotating/详细反馈采样等搜索轨迹；温度为零也不能保证外部模型服务逐位确定。每次搜索独立选择开发 Champion；必须先冻结三个搜索，再分别评价所有三个 Champion，禁止根据 final 分数选一个 seed 当总体结果。失败候选也消耗候选预算；每候选最多一次代码修复，整轮重做预算为零。

本轮 rotating 池和每轮样本都为 10 篇，因此三个 seed 的反馈论文 ID 集合相同，可能不同的是顺序；详细反思病例仅在低分并列时由随机流打破并列。各 seed 是否得到不同组织代码和 Champion 要依据运行后的谱系与源码判断，不能事先假定三次必有差异。

## 配置与启动

入口为 `deployment/run_human_smallflow_1030.py`，默认读取 `config/1030-human-smallflow/study.pending.json`。准备、冻结、运行、状态是四个明确动作。准备不会发送生成请求；存在占位符、缺少真实校准、remote 身份不符或原版 CoCo 资产不符时，冻结/启动前置拒绝。

先复制并填写 `config/1030-human-smallflow/model.template.json` 为被忽略的 `model.local.json`。填写完整 URL、模型响应身份和其他显式参数；自进化模型为用户指定的 `deepseek-v4.1-flash`。真实 key 仅放仓库被忽略的 mode-600 `.env`（变量 `ARK_API_KEY`），或者运行进程环境，禁止放入 JSON 或报告。不要使用历史探测配置代替用户配置。

把 study pending 复制为被忽略的 `study.local.json`，填写反思输出预算与总 HTTP/时间上限。真实校准预期输出为 `generation-ready/calibration-admitted.json`，未成功生成前不得冻结。实测远端 embedding `/identity` 与 `remote-services.local.json` 由部署过程记录，用户无需手填已观测身份。远端服务通过本机 SSH 隧道访问：Split `127.0.0.1:15301/v1`，Classify `127.0.0.1:15302/v1`，embedding `127.0.0.1:18310`。服务部署说明见 [remote_1030](../deployment/remote_1030/README.md)。

评分冻结使用本机官方 CoCo 源码、本机原始 Split/Classify 权重身份、BERTScore 原版离线模型，以及实测远端字节/进程/模型 watcher/SSH 隧道身份。`materialize_scoring_config` 后显式补入 SSH 身份并重算配置哈希，禁止把本地 ssh 监听进程当 vLLM。Judge 明确替换为 DeepSeek，原 CoCo 提示、解析、缺项恢复、分类与评分保持原语义；该结果应标为替换 Judge 的 CoCo，不能等同原论文 Judge 得分。默认 BERTScore 共用本机已有只读模型缓存，路径在 study 配置中显式列出，未读取旧实验代码或生成结果作为本轮输入。

从 1030 仓库根目录运行：

```bash
export PYTHONPATH="$PWD/AgentReview:$PWD/deployment"
export CUDA_VISIBLE_DEVICES=''

/data/xyj/envs/coco-original/bin/python -s -B \
  deployment/run_human_smallflow_1030.py prepare \
  --study config/1030-human-smallflow/study.local.json

/data/xyj/envs/coco-original/bin/python -s -B \
  deployment/run_human_real_preflight.py \
  --model-config config/1030-human-smallflow/model.local.json \
  --credential-env-file .env \
  --output-root artifacts/human-smallflow-1030-20261029/generation-ready-261017-literal-v2 --execute

/data/xyj/envs/coco-original/bin/python -s -B \
  deployment/run_human_smallflow_1030.py freeze \
  --study config/1030-human-smallflow/study.local.json

/data/xyj/envs/coco-original/bin/python -s -B \
  deployment/run_human_smallflow_1030.py run \
  --study artifacts/human-smallflow-1030-20261029/study.frozen.json
```

API 校准要求 empty_memory/max_memory/long_paper 三个非评估真实请求完整成功，响应身份及 prompt token 与本地完整 chat 编码一致；失败后不改写历史观测或自动继续旧 session。400 InvalidSubscription 属于配置/订阅故障，探测立即停止；用户修正配置后用新的输出目录重新校准。此处命令是启动步骤，不表示本轮已经发送或成功执行。

cloud/local 总 HTTP 尝试次数、总时限与单请求时限均保留用户填写占位符，填写后才可冻结。它们是前置上限，非预估消耗或费用，必须计入实际重发。按既定无修复名义路径，三搜索约 345 次论文评审、2070 次 Specialist/Meta 逻辑请求，另计反思、CoCo 与瞬态重试；实际次数由请求账本记录。embedding 网络请求由独立服务账本记录，不能把 CoCo/生成 HTTP 上限解释为全服务统一调用数。

## 观测、停止与恢复

```bash
/data/xyj/envs/coco-original/bin/python -s -B \
  deployment/run_human_smallflow_1030.py status \
  --study config/1030-human-smallflow/study.local.json
```

准备产物为 `pending/seed-*.protocol.pending.json` 与 `readiness.json`，存在不代表正式启动。冻结产物为 `frozen/seed-*.protocol.frozen.json`、`frozen/scoring.frozen.json` 和 `study.frozen.json`。运行状态在 `study-state.json`，每 seed 在 `runs/seed-*/search/search.json`，开发冻结在 `search/winner.json`。只有三个 winner 全部验证后才写 `all-searches-frozen.json`，随后才进入各 `final/final-test.json`。`complete` 还须核查每组20篇完整覆盖与评分回执，不能以进程存活或目录数量代替。

相同 frozen study 重新执行 run 会调用核心的身份核验和恢复逻辑，保留已有预算与请求结果；不能自动退还不确定请求、重做失败整轮或改写冻结模型/数据/代码。出现失败先检查 `failure-policy.json`、原始请求、receipt 与状态。需要改变输入/输出预算/模型条件时使用新实验身份和新输出根目录。three-search gate 在任何 final 前必须包含全部成员的当前生成身份，最终分数不回流搜索。

当前进程已由 systemd 托管，查看状态使用上面的 `status` 命令。独立监控每 30 秒写入 `monitoring/latest.json` 与 `monitoring/进度与结果.md`；最终跨 seed 分数只在三个完整最终回执均验证后发布。当前 study 绑定的是 `metadata-normalization-v1/receipt.json`，原始本地化回执保留供追溯。
