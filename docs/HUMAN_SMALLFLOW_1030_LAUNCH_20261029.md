# 1030 人工记忆小规模实验启动记录

日期：2026-10-29，Asia/Shanghai。用户配置新的 base URL 与 API key 后，明确要求开始全流程，并确认下列运行预算。

**已于 2026-10-29 12:07:05（北京时间）启动正式后台流程。** 主实验由 `agentreview-1030-human-smallflow-20261029.service` 托管，启动 PID 为 3076940。当前进入 seed 0 开发阶段，初始人工记忆向量持续落盘；seed 1000、2000 随后依次运行。最终运行状态以 `study-state.json`、各 seed 的 `search.json` 和最终评分回执为准，尚无本轮效果分数。

独立监控 `agentreview-1030-human-smallflow-monitor-20261029.service` 每 30 秒记录进度，持续写入[进度与结果](../artifacts/human-smallflow-1030-20261029/monitoring/进度与结果.md)和 [latest.json](../artifacts/human-smallflow-1030-20261029/monitoring/latest.json)。它校验主进程身份、预算和结果完整性；仅在三个 seed 的完整最终回执都通过校验后生成跨 seed N/F/E 对照与差值，不向搜索回流最终成绩。

## 冻结条件

- 记忆来源：125 篇、470 条已准入人工评审原文；保持既有来源和家族证据。
- 评价：Static 5、Rotating 10、Final 20；S2 在所有组显式关闭，历史暴露保持标注。
- 方法：`human-rule-field-paragraph-v1`；只进化 `KnowledgeBase.organize`，原文、五角色、Meta、查询与 reader 固定。
- 三次搜索：随机 seed 0、1000、2000，各 3 个新候选尝试；全部开发搜索冻结后才打开 final，保留 N/F_matched/E_matched 三组。
- 生成与反思请求模型：`deepseek-v4.1-flash`；接口实际返回版本冻结为 `deepseek-v4-1-flash-261017`。
- 输出额度：Specialist 4096、Meta 8192、反思 16384 tokens。
- 总发送上限：cloud 10000、local CoCo 50000；预检已经发送的请求也预记入账本，失败请求不退款。
- 总时限：172800 秒（48 小时），单请求 600 秒；后台进程不自动重启。

准备阶段的 cloud 21 次、本地 CoCo 2 次实际发送已预记入账本。总截止时间为 2026-10-31 10:40:55（北京时间），包含准备阶段耗时；主实验与监控服务均受该截止时间约束。

远端 `10.249.45.139` 的 Split、Classify、embedding 及模型 watcher 已重新核验就绪。使用已有精确 SSH 隧道；本地不加载 GPU 模型。生成凭据仅从 `.env` 读取，不进入 JSON、命令行或文档。

## API 校准与必要修复

首次新接口校准实际返回 `261017`，旧配置仍期望 `260910`。另外，两个角色提示的 API 输入计数比本地多 1。该次失败回执保留在 `generation-ready/`，没有改写为成功。

四个消息结尾差分探针否定了“服务端额外空行”解释。随后四个字面标记探针定位到计数器把正文中的 `<think>`、`</think>`、`<｜User｜>` 错当结构控制标记；误差随标记变化，不能用固定加 1 修正。官方 1017 [tokenizer 文件](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017/blob/1bae0e1088993b9b82de08f59de5be5a34e42170/tokenizer.json)与本地固定文件逐字节相同，SHA-256 均为 `c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b`。

修复范围限于宿主 token 计量：正文走普通 BPE，上游模板生成的控制符保留结构 ID；相邻普通片段合并编码，避免人为切断 BPE。原消息、实际 API payload、人工评审正文、角色 prompt、vendor 编码文件与 CoCo 算法均未修改。计量身份增加 `literal_body_protocol=typed-template-controls-raw-bpe-v1`，旧校准不能继续充当新协议凭证。

独立重算之前 13 次真实请求的输入计数，13/13 与 API usage 一致；另有 600 组完整 token ID 序列的独立对照。随后在新目录进行完整五场景校准：模型身份、prompt token、正常 stop 和额度均通过，生产校验器发布 verified admission。补充 Meta 提示与 thinking 反思形状各一例，也都正常 stop、输入计数一致；thinking 例观察到 9 个 reasoning tokens。

启动前完整回归为 **688 passed、113 subtests passed、0 failed**，保留 3 条 fork deprecation warnings。随后修复启动脚本解析 Python 符号链接而选错环境的问题，相关 7 项回归通过；当前冻结解释器为 `/data/xyj/envs/coco-original/bin/python`，实际前缀与 NLTK/ROUGE/BERTScore 依赖已验证。补齐官方 NLTK `punkt_tab` 资源，并保存英文资源文件哈希。监控报告另有 4 项完整回执门槛测试通过；这些测试存在重叠，不相加为独立实验样本。

冻结还发现构建清单中 `x2lBl0GRav5` 标题末尾带一个空格。只对派生元数据去除该空格，生成[新元数据回执](../data/human-smallflow-1030-20261029/metadata-normalization-v1/receipt.json)并保留原文件；canonical identity、原 corpus 字节与 ID、评价分区和家族判断均保持一致。生产协议加载器已验证完整 125/5/10/20 分区。

## 证据与观察入口

- [首次新 API 校准失败记录](../artifacts/human-smallflow-1030-20261029/generation-ready/summary.json)
- [空行假设差分探针](../artifacts/human-smallflow-1030-20261029/token-framing-probes/summary.json)
- [字面标记差分探针](../artifacts/human-smallflow-1030-20261029/literal-marker-probes/summary.json)
- [新的正式校准 admission](../artifacts/human-smallflow-1030-20261029/generation-ready-261017-literal-v2/calibration-admitted.json)
- [新的完整五场景校准](../artifacts/human-smallflow-1030-20261029/generation-ready-261017-literal-v2/summary.json)
- [Meta 与 thinking 补充检查](../artifacts/human-smallflow-1030-20261029/auxiliary-calibration-261017-literal-v2/summary.json)
- [冻结研究协议](../artifacts/human-smallflow-1030-20261029/study.frozen.json)
- [后台研究状态](../artifacts/human-smallflow-1030-20261029/study-state.json)
- [运行日志](../artifacts/human-smallflow-1030-20261029/study.systemd.log)
- [完整回归](../artifacts/human-smallflow-1030-20261029/pytest-launch-final.xml)
- [评分环境检查](../artifacts/human-smallflow-1030-20261029/scoring-environment-readiness.json)
- [准备请求预记账](../artifacts/human-smallflow-1030-20261029/preflight-budget-import.json)
- [运行步骤](HUMAN_SMALLFLOW_1030_RUNBOOK.md)
- [人工原文构建与各 seed 的解释](HUMAN_MEMORY_METHOD_AND_SEEDS_1030.md)

诊断中两例采用 32-token 上限并返回 `length`，只用作输入计数差分，不是完整审稿或正式校准成功。API 校准与离线回归证明的范围有限，不替代本轮人工记忆效果分数；实际收益待三次搜索与全部最终评价完成后报告。
