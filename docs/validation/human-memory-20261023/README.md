# human 模式离线验证回执

全部结果来自测试原文、明确标记的 FakeEmbedding、FakeCompletion 和本地 tokenizer。实际 SandboxSession/bubblewrap、宿主组织/读取、完整请求准备和配平恢复均有集成覆盖；没有真实 embedding、生成、M★ 搜索或 CoCo 调用。

最终定向复测为 **117 passed、76 subtests passed**，见 [summary.json](summary.json) 与 [pytest-final-focused.xml](pytest-final-focused.xml)。最后一次 human 空库提示收紧前的扩大回归为 **221 passed、122 subtests passed**，见 [组合回归回执](pytest-before-empty-prompt-tightening.xml)。两轮存在重叠，不能相加当作独立样本；最后定向复测覆盖全部 human 测试、旧审稿上下文准备和记忆预算测试。首轮扩大回归的 [pytest-initial.xml](pytest-initial.xml) 保留排错证据：旧的局部 backend 测试实例未执行构造函数，缺少新增模式字段。代码已补默认 AI 语义并复测；该初始文件不是最终通过回执。

复现：

```bash
PYTHONPATH=AgentReview:deployment CUDA_VISIBLE_DEVICES='' \
  /data/xyj/envs/coco-original/bin/python -s -B -m pytest \
  AgentReview/tests/test_human_*.py \
  AgentReview/tests/test_research_v2.py \
  AgentReview/tests/test_research_v2_shared_evolution.py \
  AgentReview/tests/test_research_v2_shared_memory_contract.py \
  AgentReview/tests/test_research_v2_experiment_protocol.py \
  AgentReview/tests/test_research_v2_review_preparation.py \
  AgentReview/tests/test_research_v2_shared_final_test_boundaries.py \
  AgentReview/tests/test_research_v2_memory_resume.py \
  AgentReview/tests/test_research_v2_shared_coco_integration.py \
  AgentReview/tests/test_research_v2_shared_validation_budget.py \
  AgentReview/tests/test_mstar_adapter.py \
  AgentReview/tests/test_p0_program_lifecycle.py \
  AgentReview/tests/test_model_capacity_generation.py \
  AgentReview/tests/test_reviewer_identity.py \
  AgentReview/tests/test_memory_feedback_budget.py -q \
  --junitxml=docs/validation/human-memory-20261023/pytest.xml
```

测试范围与实际准入范围分开：40/125 临时名单尚未通过完整家族门；本回执不证明真实语料构建、生产模型兼容性或真实审稿效果。
