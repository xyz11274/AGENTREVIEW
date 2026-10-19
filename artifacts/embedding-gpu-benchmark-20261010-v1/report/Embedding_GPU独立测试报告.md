# Embedding GPU 独立性能与检索一致性测试

完成时间：2026-10-10T10:05:31.217335+08:00。基于 `0930` 分支 `2829a26a`；开始前工作区干净。预算为 60 分钟、评审/CoCo/API 调用 0 次。主测试及补测均结束，测试显存已释放。输入冻结后的测试与汇总用时约 11.3 分钟，输入提取与权重哈希另计。

**建议进入后续接入设计的是双卡 GPU FP32，默认 batch=1。BF16 已改变真实检索结果，不适合作为透明加速替换。当前生产实现、MSTAR、五角色评审、CoCo 与正式实验协议均未修改，也未重跑进化实验。**

## 1. 当前调用、配置及缓存依赖

调用路径为 `APISharedBackend.embedding()`（`shared_experiment.py:150`）→ `embedding_client()`（`research_v2/embedding.py:5`）→ `create_qwen3_embedding()` → `Qwen3Embedding`。沙箱的 `toolkit.embed()` 经宿主 `MemoryToolkit.embed()` 调用同一客户端；角色写入将文本编码为向量，查询编码后调用 `VectorCollection.query()` 的 cosine 排序。

小样本冻结配置显式 `device=cpu`；适配器 `_load()` 在 CPU 选择 FP32，在 CUDA 且支持 BF16 时自动选择 BF16。因此，**只改 device 并非只改运行位置，会改变计算精度。** 本次当前适配器与该历史实验冻结副本的文件 SHA 完全相同，都是 `617f9ba2fd7e87e391b7154e18706d003b046075e02456da676cc07661949773`。

`QWEN3_MODEL_BATCH_SIZE=1` 是硬编码默认，`ResearchConfig` 与生产客户端没有传入 batch 参数。调用者即使一次提供多条文本，适配器也按 1 分批处理缺失项。未找到依据长度/显存动态选择 batch 的实现，也未找到选择 1 的对照测量依据；这是现有默认值，不是模型或 Sentence Transformers 的强制限制。本次实际 GPU 测试反而说明，在这一批文本和严格 FP32/SDPA 路径中，batch=1 更快，不能仅因默认值小就认定需要增大。

模型已通过 `_INSTANCES` 与 `self._model` 在宿主进程内复用，不会每次调用都重新加载。现有 `CachedDenseEmbedding.embed()` 的整段共享锁覆盖缓存读取及实际编码；CPU 缺失项的长编码会阻挡同时到来的缓存命中。移到独立服务主要提供 GPU 编码、跨进程模型复用与集中容量管理；锁拆分和流水线调度不在本轮实现范围。

缓存依赖完整原文哈希、模型/版本与语义 fingerprint，存储 4096 维 float32 向量及向量 SHA。角色快照恢复依赖这些确切向量，`toolkit_embed_text_v1` 会检查重建向量 SHA。**现有 fingerprint 未包含 compute dtype、实际 attention 或 TF32 配置，CPU FP32 与自动 GPU BF16 可以拥有同一个键，这是生产切换前必须处理的问题。** 输出都转成 float32，不能用输出数组 dtype 推断模型计算精度。

## 2. GPU 容量与隔离

本机为 8 张 RTX 4090 24GB。测试前 GPU 0–3 各约占 24017 MiB，GPU 4–7 各仅 15 MiB，CoCo 13098/13099 没有监听。原服务配置仍将 Split 分配到 4,5，Classify 分配到 6,7，每个 TP=2；本轮没有启动、关闭或修改这些服务，也没有操作 GPU 0–3 的现有进程。

ST 实际加载的基础模型有 7,567,295,488 个参数：FP32 权重 30,269,181,952 字节，约 28.19 GiB，无法单卡容纳。FP32 测试借用空闲 GPU 4,5，将 36 层中的前 16 层及 embedding 放到第一卡，剩余 20 层和 norm 放到第二卡，无 CPU/disk offload；BF16 随后借用 GPU 4。每个 worker 启动时检查目标卡可用显存，不在已忙卡上继续分配。

双卡采用隔离安装的 Accelerate 1.10.1 做权重 dispatch。已安装 ST 5.1.2 的 `encode()` 会调用 `.to(device)`，测试中仅拦住这一整模型搬移，保持实际 tokenization、forward、Pooling、Normalize 和 `encode()` 实现。该特殊放置只在测试进程内生效。Accelerate 位于本测试目录 `vendor/`，没有改共享环境。运行解释器为 `/data/xyj/envs/coco-original/bin/python`，其实体属于 `env_shengao`；库位置及版本见身份文件。

**当前可临时独占两卡测试；按现有分配恢复 CoCo 后没有额外 GPU 供 Embedding 同时独占常驻。** 常驻 FP32 服务需要另行明确两张独占卡或等价远端容量。单卡 BF16 也不能在保持当前 CoCo GPU 分配时获得额外独占卡。不能把当前空闲当作长期资源承诺。

## 3. 输入与编码语义控制

从已有实验的 vector_search 和 Champion（candidate-0002）五角色快照、三篇已暴露评价论文的真实检索日志提取 376 条唯一原文：354 条记忆、22 条实际编码查询，72,249 token，长度 8–1,843 token。覆盖 2 个程序 × 5 角色 × 3 论文 = 30 场景。

Champion 查询使用其原程序的 role + 原查询前 1200 字符 + 原 subcategory 前缀；这是复现已有程序，**没有新增截断规则**。每个查询/记忆都必须命中原 CPU 缓存的完整文本 SHA；快照向量 SHA 与数据库向量 SHA 必须一致。原 CPU 向量重放 30 场景时，最终选中 IDs 及顺序全部匹配历史日志。

性能对照使用相同的 28 条分层抽样真实文本，共 6,101 token，含 20 条记忆、8 条查询。CPU 新编码一轮，GPU 各 batch 新编码两轮取均值，均关闭缓存、先预热，CUDA 测量前后同步，加载时间单独记录。新 CPU 向量与这 28 条历史基准逐元素一致；其余检索基准使用原已验证哈希的 CPU 缓存向量。因此，376 条不是本轮全部重新跑 CPU 的性能测试。

冻结模型为 `Qwen/Qwen3-Embedding-8B@1d8ad4ca9b3dd8059ad90a75d4983776a23d44af`，local_files_only=True；权重分片、Tokenizer 与模型配置内容 SHA 记录在 `inputs.frozen.json`。Torch 2.7.1+cu126、Transformers 4.57.1、ST 5.1.2。三组均使用 SDPA、左侧 padding、无额外 prompt/prompt_name，保留模型 last-token pooling 与 Normalize、`encode(normalize_embeddings=True)`、最后 numpy FP32 L2 归一化。max_length=32768，先完整 tokenizer 审计，超过上限拒绝，不截断。FP32 显式关闭 TF32，加载后检查所有参数实际 dtype。

本次测试最长 1843 token，不代表已验收 32768-token 最大长度，也不代表常驻服务并发或 HTTP 端到端延迟。

## 4. 实测性能

以下为同一批 28 条文本，batch=1。查询延迟中位数来自其中 8 条查询；不是生产网络延迟或长期 P95。

| 实现 | 28条耗时/秒 | 条/秒 | 输入token/秒 | 查询中位/秒 | GPU峰值分配/GiB |
|---|---:|---:|---:|---:|---|
| CPU FP32 / 4线程 | 223.117 | 0.125 | 27.3 | 4.7738 | — |
| GPU FP32 / 双4090分层 | 3.485 | 8.035 | 1750.7 | 0.0849 | 18.58、19.36 |
| GPU BF16 / 单4090 | 1.317 | 21.253 | 4630.9 | 0.0342 | 17.62 |

同样本 FP32 GPU 比 CPU 快 64.0 倍；BF16 比 CPU 快 169.4 倍。FP32 用双卡、BF16 用单卡，因此两者差异包含拓扑差异，不能将它全部归因于 dtype。

CPU / GPU FP32 / GPU BF16 模型加载分别为 8.41 / 17.18 / 7.09 秒，未包含在上表。GPU FP32 的 PyTorch peak reserved 为 19.71 / 20.27 GiB，BF16 为 18.78 GiB；表中分配峰值不包含全部驱动开销。这些显存峰值覆盖 b1/b4/b8 与完整语料测试。

批量对照及必要的分桶补测使用完全相同的 28 条原文：

| 计算精度 | batch | 原样本次序/秒 | 按token长度排序/秒 |
|---|---:|---:|---:|
| FP32 | 1 | 3.485 | 3.372 |
| FP32 | 4 | 4.899 | 4.426 |
| FP32 | 8 | 7.768 | 4.427 |
| BF16 | 1 | 1.317 | 1.278 |
| BF16 | 4 | 1.602 | 1.473 |
| BF16 | 8 | 2.396 | 1.395 |

分桶改善了混合长短文本的 padding 浪费，但这一样本中 GPU batch=1 仍最快。结论是**优先用 GPU，保持在线 batch=1，不把增大 batch 当作本轮已证明的优化**。离线批量的数量上限与总 token 预算可配置，但其默认值应由具体长度分布决定。

完整 376 条语料按长度分桶、batch=8 的 FP32 / BF16 编码分别为 33.00 / 10.44 秒，对应 11.39 / 36.01 条/秒。它与 28 条性能样本的长度分布不同，不据此直接计算 CPU/GPU 加速倍数。

## 5. 向量、Top-K 与最终选择

| 指标 | GPU FP32 | GPU BF16 |
|---|---:|---:|
| 376条 cosine 均值 | 0.999999999994 | 0.999865440820 |
| cosine 最小值 | 0.999999999782 | 0.999337760158 |
| 最大绝对分量差 | 0.000001329 | 0.006247872 |
| Top-1 顺序完全一致 | 30/30 | 29/30 |
| Top-5 顺序完全一致 | 30/30 | 22/30 |
| Top-6 顺序完全一致 | 30/30 | 21/30 |
| Top-20 顺序完全一致 | 30/30 | 13/30 |
| Top-48 顺序完全一致 | 30/30 | 13/30 |
| 候选最终选中顺序完全一致 | 30/30 | 21/30 |
| 最终选中集合平均重合率 | 100% | 99.44% |

seed 的短记忆库少于 K 时按实际数量比较，不虚增条目。candidate-0002 的复现保留原 top48、角色过滤、正文去重、subcategory 优先与最终六条选优顺序；不是只比较一个通用向量索引。

BF16 在 Champion / CLAR / `So6YAqnqgMj` 场景替换了六条中的一条；在 Champion / SIGN / `dgWo-UyVEsa` 场景原始 Top-1 变化。BF16 b4 相对 b1 的最小 cosine 约 0.999549，说明 batch 形状本身也能影响其浮点结果。相似度很高仍不能保证检索排序或提示一致，不将 BF16 自动接入现有协议。

FP32 的当前场景检索证据通过，但 GPU 与 CPU 向量并非逐位一致。**禁止用新 GPU 向量覆盖原 CPU 快照的向量 SHA，或把旧快照重建成功假定为新的 GPU 路径已验收。** 本轮没有生成新评审或重跑 CoCo，不能由检索相同直接宣称 `Paper.` 已验证不变。

## 6. 可预计算、在线编码与缓存复用

- 已有且实际会被 embed 的完整经验原文、冻结快照记录，以及固定 seed 的确定性序列化输入可在允许的输入范围内提前编码；记录源文本、序列化版本和 SHA。原始论文文本不是现有链路统一编码单位，不能预计算整篇向量来替代当前实际输入。
- 候选的切分/压缩/拼接/角色前缀、由指令生成的 KnowledgeItem 与 Query，以及依赖当前候选的检索 probe 都属动态输入。论文标题和摘要虽固定，其实际查询仍可能由 LLM 和候选程序改变，须在完整文本确定后在线编码。
- 服务或宿主先查精确原文缓存、去重，再处理缺失项；已建记忆恢复应直接拿原 SHA 对应的向量，不重编码。全局编码缓存可复用完全相同的文本，角色/候选自己的记忆目录、collection、记录与排名仍保持现有隔离。
- CPU FP32、GPU FP32、GPU BF16 必须独立缓存身份。新身份至少包含模型/Tokenizer 内容哈希、完整 prompt、padding 与 special-token 规则、max_length/不截断契约、Pooling、各级 Normalize、compute/output dtype、attention、TF32、库版本、执行后端与版本化 batch 策略。返回 float32 不代表计算为 FP32。
- 新 GPU 目录从原文生成自己的向量及快照；保留旧 CPU 缓存、回执和快照。不能通过改旧哈希或改缓存 metadata 使历史结果看起来属于新后端。CPU 回退必须显式报告实际身份，不能往 BF16 namespace 补 CPU FP32 向量。

本轮测试向量均在 `cpu-fp32/`、`gpu-fp32/`、`gpu-bf16/` 独立保存，三组精度/后端 fingerprint 不同；未创建或改写生产 SQLite。源实验数据库加 40 个回执/快照文件在测试后重新校验，41/41 哈希未变。

## 7. 时间收益估计及最小接入设计

历史小样本：634 次 embedding 调用，7571 条请求，6699 命中、872 缺失。Embedding 累计 82.76 分钟，去并发重叠后覆盖 81.07 分钟，其中串行记忆构建内覆盖 69.86 分钟。阶段存在嵌套，不能把这些时间与 CoCo 累计耗时相加。

按本次同样本 FP32 GPU 的 28.7–64.0 倍范围做情景估算，原编码等待可减少约 78–80 分钟；其中记忆构建部分约减少 67–69 分钟。考虑其余约 11 分钟有并发重叠、GPU额外加载/服务开销，**全流程估计减少约 68–79 分钟，原约5小时22分可能约4小时03分–4小时14分**。假设为相同负载分布、独占 GPU、模型常驻且没有新 RPC/排队瓶颈；这是外推，不是已重跑验证的全流程结果。数据集扩大后仅实际 cache miss 需要编码，动态记忆/查询仍随数据量和候选数增长。

结果支持的最小后续设计：保留 `toolkit.embed(list[str])` 接口和 CPU 类，新建独立 ST FP32 worker/service 与薄客户端，明确 two-GPU device_map、dtype=FP32、SDPA、TF32=false、在线 batch=1。宿主/服务检查请求完整原文身份、返回数量/维度/finite/norm 与实际服务 fingerprint。沿用精确文本缓存，另用新精度身份和目录；模型加载/单次/总时限与有限失败处理独立配置，保留 CPU 回退入口。启用前验证快照新进程恢复及传输一致性，不改 MSTAR、五角色逻辑或原 CoCo。

**尚未决定或部署最终服务**：先解决与原 CoCo 同时运行时的独占两卡分配。没有新增容量时，只能在 CoCo 停机窗口临时用 GPU 预计算真正静态的输入、之后释放卡；动态缺失项仍走 CPU，不能称为全时 GPU 加速。BF16 如另行研究，应作为独立条件，不能冒充 FP32 的同实现加速。

## 8. 产物与复现

新增代码：`deployment/benchmark_embedding_gpu_0930.py`；没有修改任何既有 tracked 文件。输入/模型冻结：`inputs.frozen.json`、`texts.json`、`retrieval-cases.json`；结果：`summary.json`、`comparison.json`；三组身份、计时、向量、逐场景检索：各 variant 目录。分桶补测：`length-bucket-probe/`，有自己的协议和父输入哈希，不覆盖主测试。旧自动生成报告与人工修订均未改。

使用同样解释器，在新目录 `NEW_OUTPUT` 依次执行 `prepare --output NEW_OUTPUT`、CPU worker、GPU FP32 worker、GPU BF16 worker、compare。CPU 使用 CUDA_VISIBLE_DEVICES=''，FP32 使用两张经检查空闲的卡，BF16 使用一张；OMP/MKL/OPENBLAS=4。GPU FP32 的 PYTHONPATH 添加测试私有 Accelerate 1.10.1 目录；其余保留 `AgentReview:deployment`。不要直接在已有 frozen output 重新 prepare/worker。原输入路径默认指向本次已完成小样本。

参考：[ST 官方推理性能说明](https://sbert.net/docs/sentence_transformer/usage/efficiency.html)、[Accelerate dispatch_model 说明](https://huggingface.co/docs/accelerate/v1.10.1/en/package_reference/big_modeling#accelerate.dispatch_model)。实际行为以本机版本、源码和测试回执为准。
