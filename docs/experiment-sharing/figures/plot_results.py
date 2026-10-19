"""Regenerate the report figures: python3 docs/experiment-sharing/figures/plot_results.py.

Requires matplotlib. Data are read from the independently recomputed per-paper CSV.
"""

import csv
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties

HERE = Path(__file__).resolve().parent
ROWS = list(csv.DictReader((HERE.parent / "evidence/per-paper-scores.csv").open()))
FONT = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
if FONT.exists():
    plt.rcParams["font.family"] = FontProperties(fname=str(FONT)).get_name()
plt.rcParams.update({"font.size": 11, "axes.unicode_minus": False, "svg.fonttype": "none",
                     "svg.hashsalt": "agentreview-smallflow-20261009-v2"})


def scores(phase, key):
    return [float(r["Paper."]) for r in ROWS if r["phase"] == phase and r["comparison"] == key]


def save(fig, name):
    svg = HERE / f"{name}.svg"
    fig.savefig(svg, bbox_inches="tight", metadata={"Date": None})
    svg.write_text("\n".join(line.rstrip() for line in svg.read_text().splitlines()) + "\n")
    fig.savefig(HERE / f"{name}.png", dpi=180, bbox_inches="tight")
    plt.close(fig)


keys = ["coco-native", "no-memory-vector_search", "no-memory-llm_summarizer",
        "no-memory-experience_learner", "seed-vector_search", "seed-llm_summarizer",
        "seed-experience_learner", "champion"]
labels = ["CoCo Native", "无记忆 / vector 标签", "无记忆 / summarizer 标签",
          "无记忆 / experience 标签", "初始向量检索", "初始 LLM 总结",
          "初始经验学习", "冻结 Champion / candidate-0002"]
colors = ["#7b8794"] + ["#b6a3ce"] * 3 + ["#78a9cf"] * 3 + ["#e8a15b"]
fig, ax = plt.subplots(figsize=(12, 6.7))
for y, (key, label, color) in enumerate(zip(keys, labels, colors)):
    values = scores("final", key)
    ax.barh(y, mean(values), color=color, height=0.64)
    ax.scatter(values, [y - 0.12, y, y + 0.12], color="#243b53", s=25, zorder=3)
    ax.text(max(values) + 0.12, y, f"{mean(values):.3f}", va="center", fontsize=11)
ax.set(yticks=range(8), yticklabels=labels, xlim=(0, 5), xlabel="Paper.（整篇 Judge）")
ax.invert_yaxis()
ax.xaxis.grid(True, alpha=0.18)
ax.set_axisbelow(True)
ax.spines[["top", "right", "left"]].set_visible(False)
ax.set_title("冻结后测试：每臂同 3 篇论文；柱为均值，点为单篇分数", loc="left", pad=20, fontsize=15)
fig.text(0.02, -0.02, "三条无记忆标签的请求相同，应视作同一种方法的重复调用；3 篇样本不足以支持普遍提升。\n"
         "数据：smallflow-0930-20261009-v2；保留历史暴露；CoCo 指标 + DeepSeek Judge。", fontsize=10)
fig.tight_layout()
save(fig, "final-paper-scores")

keys = ["seed-vector_search", "seed-llm_summarizer", "seed-experience_learner",
        "candidate-0001", "candidate-0002", "candidate-0003"]
labels = ["向量检索种子", "LLM 总结种子", "经验学习种子", "候选 0001", "候选 0002", "候选 0003"]
development = [mean(scores("search", k)) for k in keys]
held_out = [mean(scores("final" if k.startswith("seed-") else "round-test", k)) for k in keys]
fig, ax = plt.subplots(figsize=(11, 5.8))
x = list(range(6))
ax.bar([v - 0.19 for v in x], development, 0.36, color="#78a9cf", label="固定开发集（3 篇）")
ax.bar([v + 0.19 for v in x], held_out, 0.36, color="#e8a15b", label="冻结后测试集（另 3 篇）")
for i, (a, b) in enumerate(zip(development, held_out)):
    ax.text(i - 0.19, a + 0.06, f"{a:.3f}", ha="center", fontsize=10)
    ax.text(i + 0.19, b + 0.06, f"{b:.3f}", ha="center", fontsize=10)
ax.set(xticks=x, xticklabels=labels, ylim=(0, 5), ylabel="Paper. 均值")
ax.set_title("开发集晋升与冻结后测试需分别判断", loc="left", pad=18, fontsize=15)
ax.yaxis.grid(True, alpha=0.18)
ax.set_axisbelow(True)
ax.spines[["top", "right"]].set_visible(False)
ax.legend(loc="lower right")
fig.text(0.02, -0.02, "两个集合的论文不同；本轮最终评价在冻结后执行，保留历史暴露，不能反向择优。\n"
         "候选 0002 的逐轮测试复用最终 Champion 结果，不增加独立样本数。", fontsize=10)
fig.tight_layout()
save(fig, "development-vs-heldout")
print("Wrote two figures in PNG and SVG.")
