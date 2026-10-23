# organize 与沙箱根因审计

日期：2026-10-23。此回执为离线代码与真实隔离子进程验证，不包含 embedding、生成模型、正式审稿或 CoCo 调用。数据来自显式 `offline_fixture`。共享审稿的 `schemas`、固定 `plan_review` 和当前论文 S2 能力保留。

| 编号 | 位置与触发 | 影响与复现 | 根因修复 | 验证 |
| --- | --- | --- | --- | --- |
| ORG-01 | `human_organization.validate_organize_only_candidate`，在 organize 内写 `KnowledgeBase.read = lambda ...`、模块属性或间接反射 | 旧校验只抹去函数 body 比较外层 AST，无法约束函数运行时对冻结全局的修改。新负向测试首先失败，`DID NOT RAISE HumanOrganizationError` | 明确的纯规则 AST 方言：只允许本地变量、纯内置运算、有限容器/字符串方法及直接 re 调用；禁止 self/toolkit、外部全局、反射、动态格式属性、局部导入、嵌套作用域及属性赋值。固定构造器、schema、指令、plan AST 仍逐项冻结 | 10 类 mutation/反射/越权输入拒绝；合法规则仍经真实沙箱运行 |
| ORG-02 | `organize_source` 原先把完整 HumanReviewSource 传给 worker | 候选可以观察原消息、scores、来源路径、家族/评价元数据等不必要信息；这也扩大可利用接口 | 仅传 `source_id/field_order/fields`。worker 对投影键再次校验；fields 为只读 MappingProxy，field_order 为 tuple；正文仍由宿主按原始 span 回填 | 真实进程检查发送键，完整 source 直接调用被 worker 拒绝；修改 child fields 显式失败，宿主原文不变 |
| ORG-03 | `SandboxSession._start` 在验证后再次从候选路径读取代码 | 另一写入者可能在路径验证和执行复制之间替换候选；最终文件恢复时，仅事后比较路径 hash 不能证明实际执行版本 | 先有界复制，再对实际执行副本验证；organize 同时比较预期代码字节 SHA 与 worker 载入 SHA。哈希从同一次读取的字节产生，不从可变路径二次读取冒充 | 每次真实 worker 握手校验执行身份；并行 4 个源组织结果一致 |
| ORG-04 | `sandbox_worker.py` 旧 write/read/snapshot/restore RPC 及 SQL/vector/state 还在 | 双构建模式残留，并保留任意候选内部状态和 SQL dump 的恢复攻击面 | 删除 worker 的 SQL、Chroma/vector、state 序列化和恢复实现；Python 兼容入口明确 raise；worker 只接受 organize/schemas/plan_review/close。旧 seed 明确拒绝，不迁移 | 4 个旧命令经真实 worker 均明确拒绝；冻结 plan 的当前论文 S2 能力仍可正常返回 |
| ORG-05 | organizer 只有局部输出数量限制，父进程 readline/输入读取无界；进程限额可传非法或巨大值 | 极大程序/响应、深嵌套、死循环与内存耗尽可拖垮验证或宿主 | 程序读取 256 KiB、AST 20,000 节点、10,000 spans、计划 JSON 2M 字符、wire 16M 字符；worker 在 JSON 化前验证扁平 descriptor。wall/CPU/memory 参数有界，默认内存 256 MiB、CPU 10s，写文件/core size 为 0；超额显式失败，不截断源码/正文 | 1 秒死循环、256 MiB 内存故障、超量 span、超大源码、非法 wall/CPU/memory 参数均拒绝；没有把失败当无记忆成功 |
| ORG-06 | `-I` 忽略 `PYTHONHASHSEED`，两次重放可能碰巧同序 | set 迭代次序不能因有限次重放相同就视为确定 | 纯规则方言排除 set / set comprehension / 集合位运算，允许有序 list/dict 和 sorted；同时禁用 str(iterator)、f-string、字符串百分号格式化，避免 iterator 随机内存地址参与选择；保留独立进程二次重放校验 | 4 类随机哈希迭代和 3 类 iterator 地址格式化规则拒绝；固定 seed 的 Unicode/空白/长段全覆盖与并行重放通过 |
| ORG-07 | worker 使用完整标准库模块和宽 builtin 集合 | 虽然普通名称被限制，`dataclasses.sys` 等库内部引用会扩大反射和环境访问攻击面 | worker 仅导入 dataclasses.dataclass 与 re 的有限函数 facade，候选 builtin 显式白名单；无文件、网络、环境、生成、embedding 或日志能力。正式运行仍要求 bubblewrap 网络/文件 namespace 隔离 | 非法来源属性、模块间接访问、反射、生成接口均被拒绝；真实隔离进程正常组织与 S2 计划通过 |

| ORG-08 | static_check 要求每个导入都被当前body引用，而外层imports又冻结 | 合法纯字符串/列表组织器不再使用re时被拒绝，M★无法只改body完成该类改进；迁移后的列表解析测试复现 unused import re 错误 | 移除“必须使用全部冻结imports”规则；允许的库仍只有dataclasses/re，外层imports AST仍与固定seed一致，worker只暴露受限facade | 真实沙箱列表切片/代码围栏规则返回精确原文span，M★合法patch/repair路径通过 |

固定 seed 已移除 inert write/read 方法；当前运行程序只维护人工原文规则组织。历史 seed 文件、快照、结果的保留由上层清理回执单列，不在本项删除历史产物。

离线命令（2026-10-23，最后一次本分项执行）：

```bash
PYTHONPATH=AgentReview:deployment /data/xyj/envs/coco-original/bin/python -m pytest \
  AgentReview/tests/test_human_organization.py \
  AgentReview/tests/test_human_organizer_hardening.py \
  AgentReview/tests/test_p0_program_lifecycle.py \
  AgentReview/tests/test_mstar_adapter.py \
  AgentReview/tests/test_research_v2_validation_failure_scope.py \
  AgentReview/tests/test_mstar_list_parsing.py \
  AgentReview/tests/test_research_v2_hidden_tool_failure.py -q --disable-warnings
```

结果：`64 passed, 19 subtests passed in 5.54s`。使用真实 bubblewrap 子进程，无模型服务调用。根测试回执应以最后整合版本的回归结果为准。

检查范围内：Unicode codepoint 半开区间、首尾空白、长空白块、重叠并集、多角色/ALL 路由、自由 text/body 夹带、未知字段、越界与 bool 坐标、单角色空库及五角色全空拒绝均有离线断言。此类验证不能证明任意 Python 或 OS sandbox 不存在未知漏洞；接口现在主动限制为纯规则方言。真实 40 篇来源验收、真实模型容量/质量均不属于本分项已完成证据。

旧测试按新职责迁移，未用skip掩盖废弃功能：lifecycle断言旧seed/SQL/state路径明确拒绝；M★使用RecordedClient验证合法organize patch、full-code fallback、repair、有限格式修复与逐步patch；字符串/列表解析仍经真实组织器返回原文span；基础设施失败保留原异常类别；授权S2故障使RPC会话中毒且不能继续发布结果。RecordedClient无网络请求，不是M★真实调用回执。


主代理整合补充 ORG-09：纯规则 organize 的执行 TimeoutError 原先被 failure_detail 当作模型服务超时。真实无限循环最小测试复现 category=shared_runtime；现只在 organize 命令执行边界抛 OrganizationDeadlineExceeded（候选预算失败）。worker 启动及真正基础设施 TimeoutError 保留共享故障分类。`test_pure_organizer_deadline_is_candidate_failure_not_model_outage` 与完整资源组通过；最终统一回执见主报告。
