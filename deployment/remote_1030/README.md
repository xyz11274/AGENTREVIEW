# 1030 远端 CoCo 与人工记忆编码服务

本目录提供远端部署工具，服务均绑定远端 `127.0.0.1`，通过 SSH 隧道供实验主机访问。生成模型和 Judge 的 URL、模型、凭据变量由用户配置；部署工具不包含真实密钥。自进化模型按用户要求使用 `deepseek-v4.1-flash`。服务就绪不等于全流程实验完成。

## 已确认与待填写

2026-10-29 父代理只读核实：目标主机 `10.249.45.139` 可通过 `xyj` 登录，目标新目录 `/data0/xyj/shengao/AgentReview_1030_runtime`。原版权重位于 `/data0/xyj/shengao/CoCoReviewBench/model/{split_model,classify_model}`。HF 缓存 `/data0/xyj/.cache/huggingface` 已含固定 revision 的 Qwen3-Embedding-8B。

远端 embedding 环境 `/data0/xyj/miniconda3/envs/env_shengao/bin/python` 已观察到 torch 2.7.1、transformers 4.57.1、sentence-transformers 5.1.2、accelerate 1.11.0；CoCo 服务环境 `/data0/xyj/miniconda3/envs/qwen38serve/bin/python` 已观察到 vLLM 0.20.1。软件版本和可用 GPU 需在实际启动时再次检查，不能把历史服务兼容性直接当作本次响应验收。

`.pending.json` 和 `.service.in` 中的 `<FILL_...>` 必须全部替换。GPU、端口和容量由本次实际分配决定；模板故意不提供未经现场验证的可执行值。建议配置单卡 FP32 embedding，Split、Classify 各自独占其他卡。不要复用别人已有进程的卡，不要全局停止服务。

## 人工记忆单 lane 编码

历史 `deployment/embedding_service_0930.py` 固定 GPU 7、1，旧 `RemoteFP32Embedding` 自动组合 GPU/本地 CPU 两条 lane；当前人工记忆验证器拒绝这种 provider。因此本目录服务和客户端采用一个远端固定 lane。远端 CPU 仅用于初始 FP32 模型加载，编码统一在显式分配的远端 GPU 上完成，不回退到实验主机 CPU。

`embedding_service.py` 复用原 `memory_evolution.embedding_adapter.Qwen3Embedding` 的完整输入 tokenizer、最后 token pooling 和归一化，保留 FP32、SDPA、batch=1；多卡只改变固定模型分片。服务绑定实际模型文件、源码、GPU UUID、分片与依赖身份。启动后 `/identity` 才给出可冻结的 `fingerprint` 与 `human_compute_identity`。不能事先把请求配置抄成“已验证”身份。

准备 config 时冻结 snapshot 下全部文件 SHA-256（排除 `.cache`、`.git` 内部文件），包括所有权重、`modules.json`、Pooling 配置、SentenceTransformer 配置与 tokenizer 配置。服务还核查实际 Pooling 模块只启用 last-token，禁止 mean/CLS/max 等其他 pooling。`max_input_tokens` 是显式部署容量；可以从保守的 1843 开始做现场容量验证，不能把旧硬件观察当作新硬件上限。原输入超过该容量直接拒绝，不裁剪、不改写、不回退。单 GPU 应容纳 FP32 8B 权重及实际输入的峰值；不足时需新分配并产生新 lane 身份。

从远端 runtime 根目录启动，以下变量均须先填写：

```bash
export HF_HOME=/data0/xyj/.cache/huggingface
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export PYTHONPATH="$PWD/AgentReview"
export CUDA_VISIBLE_DEVICES='<FILL_ALLOCATED_GPU_IDS_COMMA_SEPARATED>'
/data0/xyj/miniconda3/envs/env_shengao/bin/python -s -B \
  deployment/remote_1030/embedding_service.py \
  --config '<FILL_ABSOLUTE_COMPLETE_ENCODER_CONFIG>'
```

`--validate-only` 只验证配置，不加载模型。可以填写 `.service.in` 后安装为独立 user service；模板本身不会被脚本自动安装、启动或覆盖。

客户端接口：

```python
from remote_1030.embedding_client import RemoteSingleLaneEmbedding
client = RemoteSingleLaneEmbedding(service={
    "url": "<FILL_LOCAL_SSH_TUNNEL_URL>",
    "timeout_seconds": 180,
    "fingerprint": "<COPY_OBSERVED_PROVIDER_FINGERPRINT>",
    "human_compute_identity": {...},  # COPY THE OBSERVED /identity OBJECT
})
```

构造函数先检查 `/identity`，后续 `/audit` 和 `/encode` 每次都校验指纹与 human 身份。输出必须为 4096 维有限、单位归一 FP32 向量。请求失败直接报错，禁止自动改用其他 lane。正式协议必须通过核心选择入口显式启用该 client；仅放置本目录文件不会改变默认 provider。

## 原 CoCo Split / Classify

`coco_control.py` 在显式分配 GPU、模型目录、端口和启动内存检查通过后调用现有 `deployment/coco_services.py`。启动参数沿用原服务，包括 Split 的 YaRN、Split/Classify thinking 内容与原解析契约；没有修改 CoCo 提示、解析、回收、分类和评分。它只按记录的 PID/UID/启动时间/命令停止本部署进程，不处理其他用户的服务。

```bash
/data0/xyj/miniconda3/envs/env_shengao/bin/python -s -B \
  deployment/remote_1030/coco_control.py plan \
  --config '<FILL_COMPLETE_COCO_CONFIG>' --role split
/data0/xyj/miniconda3/envs/env_shengao/bin/python -s -B \
  deployment/remote_1030/coco_control.py start \
  --config '<FILL_COMPLETE_COCO_CONFIG>' --role split
```

Classify 替换 `--role classify`。`status` 检查记录身份，`stop` 只停止精确匹配的本部署进程。`/health` 与 `/v1/models` 检查服务；需要另做真实 Split/Classify 请求和完整 CoCo 验收。Judge 使用独立 API 配置，不在此启动第三个本地模型。

## 隧道与验收

使用已确认的 SSH 主机密钥，设置 `ExitOnForwardFailure=yes`，为三个远端 loopback 端口分别显式分配本地转发端口。不要把远端服务直接开放到公网。隧道和服务 PID 必须在本次部署回执记录，禁止按进程名称批量终止。

顺序为：配置完整性与所有权检查 → 模型文件校验 → 远端启动 → health/models/identity → 非评估文本编码和容量检查 → 本地单 lane client 身份验证 → 原 CoCo Split/Classify 响应验收 → 生成/Judge真实API校准 → 新 frozen 实验协议 → 人工记忆全流程。任何结果都应保留原始响应和阶段回执。缺少生成配置或 API 订阅不可用时，服务可验收，正式实验继续等待配置，不能报告人工记忆已有效。
