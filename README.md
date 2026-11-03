# AgentReview

AgentReview 使用人工评审原文记忆、五个固定审稿角色、Meta 汇总和 CoCo 评分，离线演化共享的原文组织规则。候选只修改 `KnowledgeBase.organize`，原文内容、固定 reader 和角色职责保持冻结。

- [架构说明与人工审查指南](docs/architecture.md)
- [清理与重构说明](docs/cleanup.md)
- [领域术语](CONTEXT.md)

## 项目结构

```text
configs/             通用配置模板
scripts/             生产命令的薄入口
src/agentreview/     实验、记忆、审稿、评分与运维实现
src/memory_evolution/ 编码适配器
src/agentreview/resources/  随包分发的提示与冻结身份
src/agentreview/research_v2/vendor/  上游许可与固定编码资源
tests/               必要的行为、隔离和恢复回归
docs/                当前架构与更新说明
pyproject.toml       构建、依赖、命令和测试配置
```

代码仓不分发机器配置、论文数据集、旧实验输出、冻结运行实例和历史检验报告。源数据与运行产物由用户在仓库外管理；本地工作目录中的 `data/`、`outputs/` 等路径也被 Git 忽略。

## 安装与测试

需要 Python 3.11 或更新版本。在项目根目录执行：

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
agentreview --help
```

`pyproject.toml` 是依赖和构建配置的唯一入口。测试默认不需要真实模型服务；需要官方 CoCo 源码的用例通过 `AGENTREVIEW_COCO_ROOT` 显式选择本地 checkout，未配置时跳过这些外部集成用例。

## 配置与运行

复制 [model.example.json](configs/model.example.json) 为本地模型配置，按 [study.json](configs/study.json) 填写预算和服务参数。真实响应模型身份必须显式填写；模板中的 `__FILL_...__` 不能用于正式运行。

环境变量名称见 [.env.example](.env.example)。该文件只列名称；凭据由用户自己的环境或私有 `.env` 提供。`AGENTREVIEW_INPUTS` 指向外部输入包，`AGENTREVIEW_RAW_TRAIN` 明确指定可信人工评审原始导出。缓存位置可由 `AGENTREVIEW_CACHE_DIR` 配置，默认放用户缓存目录。

```bash
python scripts/study.py --help
python scripts/study.py status --study configs/study.json
python scripts/calibrate.py --help
python scripts/embedding_service.py --help
python scripts/coco_service.py --help
python scripts/tunnels.py --help
python scripts/monitor.py --help
```

工作区默认为当前目录，可通过 `AGENTREVIEW_WORKSPACE` 显式指定。配置支持相对路径和环境变量；私有配置、真实模型目录与运行观察不写入代码仓。`prepare` 准备协议，`freeze` 核验真实输入与服务身份，`run` 执行已冻结的实验；模板存在不表示实验已就绪。

CoCo 官方提示、解析、缺段恢复、分类、fallback 和评分语义保持不变。Judge 沿用授权的 DeepSeek 替换，其结果身份需与原始 Judge 区分。离线测试通过不等于真实模型验收或记忆收益。
