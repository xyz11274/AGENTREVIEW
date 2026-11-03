# AgentReview 1030 领域术语

本术语表描述人工评审原文记忆与共享组织程序自进化的当前领域语言。

## 审稿与记忆

**Specialist Reviewer**:
承担 QUAL、CLAR、SIGN、ORIG 或 POL 中一个固定职责的审稿主体。
_Avoid_: CoCo Reviewer、第六个 Specialist

**Specialist Review**:
一个固定角色对一篇论文生成的完整审稿结果。
_Avoid_: Memory Chunk、Final Review

**Five-Review Bundle**:
同一论文五份 Specialist Review 按 QUAL、CLAR、SIGN、ORIG、POL 固定顺序组成的集合。
_Avoid_: 平均分、Meta Review

**Meta Reviewer**:
依据论文和 Five-Review Bundle 生成最终汇总评审的无状态汇总者。
_Avoid_: 第六个 Specialist、独立演化角色

**Final Review**:
交给 CoCo 评分的完整最终评审；当前主路径由 Meta 汇总生成。
_Avoid_: 单角色评分、观点碎片

**Human Review Source**:
具有原始消息、字段、来源身份和准入证据的人工评审原文。
_Avoid_: AI 摘要、来源论文正文

**Canonical Corpus**:
由准入的 Human Review Source 构成、内容与来源身份冻结的语料集合。
_Avoid_: 可修改记忆库、运行时生成经验

**Organization Program**:
五个固定角色共同采用的人工原文组织规则；每个候选是一份共享规则版本。
_Avoid_: 五个独立候选、可任意演化的 reader

**SpanPlan**:
描述单条人工评审原文字段中连续片段的组织结果，每段保留原文位置与来源身份。
_Avoid_: 生成摘要、改写评审

**Reviewer Memory**:
某一角色在共享组织规则下形成的独立冻结检索视图。
_Avoid_: 五角色共享可变状态

**Host Read Ledger**:
记录记忆读取授权、累计暴露和完成结果的宿主账本，支撑同一次读取的可核验重放。
_Avoid_: 可重置的检索次数、普通日志

## 演化与比较

**Search Random Seed**:
控制一次自进化搜索中随机选择的数值种子。
_Avoid_: 初始组织规则、Memory Seed

**Evolution Attempt**:
一次父代选择、开发反馈、组织规则变异、有限修复及候选结果记录；失败也消费尝试预算。
_Avoid_: 成功子代数量、隐式无限重试

**Evolution Fitness**:
完整 Final Review 在固定开发评价集上的标准 CoCo Table-1 `Paper.` 聚合成绩。
_Avoid_: 五角色分数平均、最终测试成绩

**Champion**:
同一可比开发评价条件下选出的冻结最优候选。
_Avoid_: 测试集选优、未完成候选

**N / F_matched / E_matched**:
关闭记忆的对照、初始组织规则的配对记忆对照、演化 Champion 的配对记忆组；配对条件用于约束记忆 token 暴露。
_Avoid_: CoCo Native Baseline、严格无偏因果结论

**Frozen System Bundle**:
将组织程序、角色记忆、角色职责、生成配置和相关身份固定后的待评价系统。
_Avoid_: 可直接套用任意新源码的 checkpoint

**Evaluation Receipt**:
绑定预定论文集合、冻结输出、评分条件、逐篇结果及聚合成绩的可核验评价凭据。
_Avoid_: 成功子集均分、服务在线记录

## 数据与失败边界

**Research Work Family**:
同一研究工作及其修订、预印本和发表版本构成的身份集合。
_Avoid_: 仅标题相同、单个 paper ID

**Development Partitions**:
供组织构建、反思和开发选优使用的数据分区。
_Avoid_: 最终测试调参来源

**Sealed Final Evaluation**:
在所有待比较系统冻结后打开的最终评价；历史暴露由实际用途记录标注。
_Avoid_: 自动等同严格未见盲测

**Paper-Local Failure**:
单篇论文在审稿或评分阶段耗尽预算后的失败结果，仍属于原定样本集合。
_Avoid_: 静默删除样本、补零分数

**Candidate-Local Failure**:
候选组织程序违反冻结执行契约并耗尽有限修复预算的失败。
_Avoid_: 基础设施故障、低分候选

**Infrastructure Failure**:
共享模型、磁盘或运行依赖不可用所造成的运行暂停。
_Avoid_: 候选违规、成功完成

**CoCo Evaluation**:
对完整已保存评审执行标准观点拆分、分类和评价的评分过程。
_Avoid_: 记忆生成器、进化程序
