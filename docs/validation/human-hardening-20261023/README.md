# 唯一 human 链路最终离线回归

2026-10-23，最终代码版本全量执行：**543 passed，113 subtests passed，106.94 秒；0 failed、0 errors。**

- [最终 JUnit](pytest-final.xml)
- [源码及回执 SHA-256、边界与状态](summary.json)
- [首次整合回归与两处失败证据](pytest-integration-first.xml)：528 passed / 2 failed；恢复的 tuple/list 边界缺陷已做根因修复，旧反思接口测试已按 human-only 迁移。不是最终回执。
- [问题、修复与真实证据缺口](../../audits/2026-10-23-human-hardening/README.md)

复现命令（仓库根目录）：

```bash
PYTHONPATH=AgentReview:deployment CUDA_VISIBLE_DEVICES='' \
  /data/xyj/envs/coco-original/bin/python -s -B -m pytest AgentReview/tests -q \
  --junitxml=docs/validation/human-hardening-20261023/pytest-final.xml
```

这是最终源码冻结后的整合回归，包含来源准入、旧模式拒绝、沙箱/资源负向、缓存/账本/并发/故障注入、token 配平/恢复，以及正常五角色审稿、Meta、M★ patch/repair、CoCo cohort/原始语义和失败恢复。

测试数据、编码器、Completion 和 CoCo stage transport 都是明确标记的替身；真实隔离子进程及本地 token 计算确实执行。原始 OpenReview 只读用于元数据核查。没有真实 embedding、审稿、M★ 搜索或 CoCo 请求，也没有把替身分数写为正式结果。

测试替身验证通过与真实 40 篇验收待完成是两个状态。40/125 共 165 篇、611 条候选已核对 raw 定位和字段，但正式家族准入仍为 0；正式配置没有模型计量证据就拒绝运行。旧快照和历史实验文件保留，不能作为本轮新协议结果复用。
