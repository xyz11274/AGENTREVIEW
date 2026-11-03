"""Read-only artifact watcher and derived report; never executes experiment work.

Reads process metadata, manifests and score receipts only. It does not open
paper assets, prompts, raw model responses, keys, or matched-message records.
Only monitoring/latest.json and monitoring/进度与结果.md are written.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
from agentreview.research_v2.paths import resolve_path, system_path
import tempfile
import time

SEEDS = [0, 1000, 2000]
KINDS = {"no_memory": "N", "seed": "F_matched", "champion": "E_matched"}
TZ = timezone(timedelta(hours=8))


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def file_ref(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def checked(ref):
    path = Path(ref["path"])
    if path.suffix != ".json" or file_ref(path)["sha256"] != ref["sha256"]:
        raise ValueError("Derived report source binding changed: " + str(path))
    return read(path)


def self_hash(value, field):
    if value.get(field) != digest({key: item for key, item in value.items() if key != field}):
        raise ValueError("Derived report source self hash is invalid: " + field)


def process_status(state):
    result = {"pid": state.get("pid"), "expected_start_ticks": state.get("process_start_ticks"),
              "recorded_status": state.get("status"), "alive_matching": False}
    if state.get("status") != "running":
        return result
    try:
        proc = system_path("proc", str(int(state["pid"])))
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        result.update(observed_start_ticks=fields[19], proc_state=fields[0],
                      uid_matches=proc.stat().st_uid == os.getuid())
        result["alive_matching"] = bool(result["expected_start_ticks"] is not None
            and fields[19] == str(result["expected_start_ticks"])
            and fields[0] != "Z" and result["uid_matches"])
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        pass
    return result


def arms(final):
    recipes = final.get("recipes", {})
    found = {}
    for key, recipe in recipes.items():
        arm = KINDS.get(recipe.get("kind"))
        if arm is None or arm in found:
            raise ValueError("Final recipes must contain exactly one N/F_matched/E_matched arm")
        found[arm] = (key, recipe)
    if set(found) != set(KINDS.values()) or set(final.get("results", {})) != set(recipes):
        raise ValueError("Final results omit or add a prespecified human comparison arm")
    return found


def score_receipt(ref, paper_ids, *, result, candidate_key, atomic_only=False):
    receipt = checked(ref)
    protocol = receipt.get("protocol")
    allowed = {"research-v2-development-coco-receipt-v1", "research-v2-composed-coco-receipt-v1"}
    if protocol not in allowed or (atomic_only and protocol != "research-v2-development-coco-receipt-v1"):
        raise ValueError("Unknown or recursively composed score receipt")
    self_hash(receipt, "receipt_id")
    if (receipt.get("status") != "complete" or receipt.get("partition") != "sealed_test"
            or receipt.get("purpose") != "final_test" or receipt.get("review_target") != "final"
            or receipt.get("paper_ids") != paper_ids or receipt.get("expected_count") != len(paper_ids)
            or receipt.get("complete_count") != len(paper_ids)
            or receipt.get("candidate_id") != candidate_key
            or receipt.get("candidate_identity") != result.get("identity")
            or receipt.get("evaluation_epoch") != result.get("evaluation_epoch")):
        raise ValueError("Score receipt is incomplete or belongs to another final cohort/candidate")
    rows = receipt.get("rows", [])
    persisted = [checked(binding) for binding in receipt.get("papers", [])]
    if persisted != rows or [row.get("paper_id") for row in rows] != paper_ids:
        raise ValueError("Score rows differ from their exact persisted complete cohort")
    values = []
    for row in rows:
        value = row.get("metrics", {}).get("Paper.")
        if (row.get("status") != "complete" or row.get("metric_counts", {}).get("Paper.") != 1
                or type(value) not in (int, float) or not math.isfinite(value)):
            raise ValueError("Every final paper requires a finite applicable Paper. score")
        for key in ("partition", "candidate_id", "evaluation_epoch", "run_id", "scoring_protocol"):
            if row.get(key) != receipt.get(key):
                raise ValueError("Persisted paper scoring identity differs from its receipt")
        values.append(value)
    if not values:
        raise ValueError("An empty final cohort cannot produce an effect score")
    mean = sum(values) / len(values)
    aggregate = receipt.get("aggregate", {})
    for declared in (receipt.get("mean_score"), aggregate.get("absolute_scores", {}).get("Paper.")):
        if type(declared) not in (int, float) or not math.isclose(declared, mean, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("Declared Paper. mean differs from the complete per-paper observations")
    if aggregate.get("paper_counts", {}).get("Paper.") != len(values):
        raise ValueError("Paper. aggregate denominator differs from the final cohort")
    if protocol == "research-v2-composed-coco-receipt-v1":
        children = receipt.get("children", [])
        if len(children) != len(paper_ids):
            raise ValueError("Composed final receipt lacks one atomic receipt per paper")
        child_rows = []
        for pid, child_ref in zip(paper_ids, children):
            child = checked(child_ref)
            child_result = {**result, "identity": child.get("candidate_identity")}
            score_receipt(child_ref, [pid], result=child_result, candidate_key=candidate_key, atomic_only=True)
            child_rows.extend(child["rows"])
            for key in ("partition", "candidate_id", "evaluation_epoch", "run_id", "scoring_protocol"):
                if child.get(key) != receipt.get(key):
                    raise ValueError("Atomic final score receipt belongs to another composed assessment")
        if child_rows != rows:
            raise ValueError("Composed scores differ from their bound atomic observations")
    return {"mean": mean, "count": len(values), "assessment": ref, "receipt_id": receipt["receipt_id"]}


def candidate_summary(search, policy):
    attempts = []
    for ordinal, attempt in sorted(search.get("attempts", {}).items(), key=lambda pair: int(pair[0])):
        candidate = search.get("recipes", {}).get(attempt.get("candidate_key"), {}).get("candidate", {})
        attempts.append({"ordinal": ordinal, **{key: attempt.get(key) for key in
            ("status", "parent_key", "candidate_key", "program_sha256", "duplicate_parent_code",
             "rotating_paper_ids", "reflection_case_ids")},
            "parent_id": candidate.get("parent_id"), "lineage": candidate.get("lineage", []),
            "candidate_program_sha256": candidate.get("program_sha256")})
    winner = (search.get("winner") or {}).get("winner", {})
    return {"attempts": attempts,
            "winner": {key: winner.get(key) for key in ("key", "candidate_id", "parent_id", "program_sha256")},
            "candidate_failures": policy.get("candidate_failure_budget", {}).get("used"),
            "failure_limit": policy.get("candidate_failure_budget", {}).get("limit")}


def full_results(root, study, final_states):
    gate = read(root / "all-searches-frozen.json")
    if (gate.get("protocol") != "three-search-freeze-v1" or gate.get("status") != "all_frozen"
            or gate.get("random_seeds") != SEEDS or gate.get("generation_identity") != study.get("generation_identity")):
        raise ValueError("Final report requires the complete all-searches generation freeze")
    systems = {member["seed"]: member for member in gate.get("systems", [])}
    if set(systems) != set(SEEDS) or len(gate.get("systems", [])) != 3:
        raise ValueError("All-searches freeze omits a prespecified search")
    report = []
    common_paper_ids = None
    for member in study["searches"]:
        seed = member["seed"]
        protocol = checked(member["protocol"])
        manifest = checked(protocol["splits"]["sealed_test"])
        paper_ids = [row["paper_id"] for row in manifest["records"]]
        if len(paper_ids) != 20 or len(set(paper_ids)) != 20:
            raise ValueError("This study requires all 20 prespecified final papers")
        if common_paper_ids is not None and common_paper_ids != paper_ids:
            raise ValueError("Independent searches do not share the same final cohort")
        common_paper_ids = paper_ids
        system = systems[seed]
        if system["protocol"] != member["protocol"]:
            raise ValueError("All-searches freeze names another experiment protocol")
        winner = checked(system["frozen_system"])
        self_hash(winner, "freeze_id")
        final = final_states[seed]
        if (winner.get("status") != "complete" or final.get("freeze_id") != winner.get("freeze_id")
                or winner.get("generation_identity") != gate["generation_identity"]
                or winner.get("experiment_protocol_sha256") != digest(protocol)):
            raise ValueError("Final evaluation differs from its frozen development system")
        mapped = arms(final)
        scores = {}
        for arm, (key, recipe) in mapped.items():
            result = final["results"][key]
            original_key = winner["winner"]["key"] if arm == "E_matched" else key
            original_recipe = winner["recipes"][original_key]
            if (result.get("status") != "complete" or recipe.get("paper_ids") != paper_ids
                    or recipe.get("split") != "sealed_test"
                    or recipe.get("candidate") != original_recipe.get("candidate")
                    or recipe.get("memory_enabled") is not (arm != "N")
                    or result.get("identity", {}).get("candidate") != recipe.get("candidate")
                    or result.get("identity", {}).get("experiment_protocol_sha256") != digest(protocol)):
                raise ValueError("Final arm lacks complete matched candidate/cohort evidence")
            program = recipe["candidate"]["program"]
            if (file_ref(program["path"])["sha256"] != program["sha256"]
                    or recipe["candidate"].get("program_sha256") != program["sha256"]):
                raise ValueError("Final candidate source bytes differ from their frozen hash")
            score = score_receipt(result["assessment"], paper_ids, result=result, candidate_key=key)
            if type(result.get("static_score")) not in (int, float) or not math.isclose(
                    result["static_score"], score["mean"], rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError("Final result score differs from its bound complete assessment")
            scores[arm] = score
        fixed = mapped["F_matched"][1]["candidate"]
        evolved = mapped["E_matched"][1]["candidate"]
        quotas = checked(final["human_matched_quotas"])
        if (quotas.get("prepared_before_generation") is not True
                or quotas.get("protocol") != "human-final-quota-table-v1"
                or quotas.get("frozen_system") != system["frozen_system"]
                or quotas.get("experiment_protocol_sha256") != digest(protocol)
                or quotas.get("summary", {}).get("pair_count") != len(paper_ids) * 5):
            raise ValueError("Final comparison lacks pre-generation matched quotas")
        report.append({"seed": seed, "scores": scores,
            "E_minus_F": scores["E_matched"]["mean"] - scores["F_matched"]["mean"],
            "E_minus_N": scores["E_matched"]["mean"] - scores["N"]["mean"],
            "champion_is_initial_seed": evolved.get("candidate_id") == fixed.get("candidate_id"),
            "champion_program_matches_fixed_seed": evolved.get("program_sha256") == fixed.get("program_sha256"),
            "matched_input_summary": {key: quotas.get("summary", {}).get(key) for key in
                ("pair_count", "identical_input_pairs", "effective_nonzero_nonidentical_pairs", "evidence_state")}})
    return report


def sample(root, now=None):
    now = time.time() if now is None else now
    state_path = root / "study-state.json"
    state = read(state_path) if state_path.is_file() else {}
    budget_path = root / "call-budget.json"
    budget = read(budget_path) if budget_path.is_file() else {}
    process = process_status(state)
    deadline = budget.get("deadline_at")
    latest = {"protocol": "study-derived-monitor-v1", "observed_at": now,
        "observed_time": datetime.fromtimestamp(now, TZ).isoformat(timespec="seconds"),
        "status": "running" if state else "awaiting_main", "stage": state.get("stage"), "active_seed": state.get("seed"),
        "main_process": process, "recorded_main_status": state.get("status"),
        "budget": {key: budget.get(key) for key in ("used", "limits", "started_at", "deadline_at")},
        "deadline_remaining_seconds": max(0.0, deadline - now) if type(deadline) in (int, float) else None,
        "human_vector_cache_records": sum(1 for path in (root / "human-vector-cache").glob("*.json") if path.is_file()),
        "members": [], "results": None,
        "evidence_scope": "Derived presentation from bound final score receipts, complete persisted score rows and cohort metadata; no new CoCo scoring or full benchmark revalidation"}
    finals = {}
    for seed in SEEDS:
        run_root = root / f"runs/seed-{seed}"
        search_path = run_root / "search/search.json"
        policy_path = run_root / "search/failure-policy.json"
        final_path = run_root / "final/final-test.json"
        search = read(search_path) if search_path.is_file() else {}
        policy = read(policy_path) if policy_path.is_file() else {}
        final = read(final_path) if final_path.is_file() else {}
        finals[seed] = final
        latest["members"].append({"seed": seed, "development_status": search.get("status", "not_started"),
            "controller_status": policy.get("status"), "final_status": final.get("status", "not_started"),
            "completed_development_groups": sum(value.get("status") == "complete" for value in search.get("results", {}).values()),
            "completed_final_groups": sum(value.get("status") == "complete" for value in final.get("results", {}).values()),
            **candidate_summary(search, policy)})
    all_final = all(finals[seed].get("status") == "complete" for seed in SEEDS)
    if all_final:
        study = read(root / "study.frozen.json")
        self_hash(study, "study_sha256")
        if [member["seed"] for member in study["searches"]] != SEEDS:
            raise ValueError("Derived report cannot omit or reorder search members")
        latest["results"] = full_results(root, study, finals)
        latest["status"] = "complete"
    if state.get("status") in {"failed", "stopped_incomplete", "paused", "interrupted", "ended"}:
        latest.update(status="failed", reason="Main process recorded a non-complete terminal state")
    elif state.get("status") == "running" and not process["alive_matching"]:
        latest.update(status="failed", reason="Main PID/start identity exited or changed")
    elif state.get("status") == "complete" and not all_final:
        latest.update(status="failed", reason="Main says complete but prespecified final receipts are incomplete")
    elif not all_final and type(deadline) in (int, float) and now >= deadline:
        latest.update(status="deadline", reason="Frozen whole-study deadline reached")
    return latest


def markdown(value):
    lines = ["# 人工记忆实验：进度与结果", "", f"更新时间：{value['observed_time']}", "",
        f"状态：**{value['status']}**；阶段：{value.get('stage')}；当前 seed：{value.get('active_seed')}。",
        f"主进程 PID：{value['main_process'].get('pid')}；PID/start 匹配：{value['main_process']['alive_matching']}。", ""]
    if value.get("reason"):
        lines.extend(["停止原因：" + value["reason"], ""])
    budget = value["budget"]
    lines.extend([f"预算已用/上限：{budget.get('used')} / {budget.get('limits')}；距冻结截止时间剩余 {value.get('deadline_remaining_seconds')} 秒。",
        f"人工向量缓存记录：{value['human_vector_cache_records']}。缓存条目数只表示已保存的编码结果，不作为全实验进度分母或效果得分。", "",
        "| seed | 开发 | 完成开发组 | 候选尝试 | 候选失败 | final | 完成 final 组 |",
        "|---|---|---:|---:|---:|---|---:|"])
    for member in value["members"]:
        lines.append(f"| {member['seed']} | {member['development_status']} | {member['completed_development_groups']} | {len(member['attempts'])}/3 | {member.get('candidate_failures')} | {member['final_status']} | {member['completed_final_groups']}/3 |")
    lines.extend(["", "## 已完成的跨 seed 对照", ""])
    if value.get("results") is None:
        lines.append("三个 seed 的 final 尚未全部完成并通过回执/完整 cohort 检查，暂不发布效果分数。")
    else:
        lines.extend(["以下仅重排真实回执中的 Paper.，没有发起新评分。每个 seed 的三组均包含相同 20 篇；三个 seed 不是 60 篇独立测试论文。", "",
            "| seed | N | F_matched | E_matched | E−F | E−N |",
            "|---|---:|---:|---:|---:|---:|"])
        for row in value["results"]:
            scores = row["scores"]
            lines.append(f"| {row['seed']} | {scores['N']['mean']:.6f} | {scores['F_matched']['mean']:.6f} | {scores['E_matched']['mean']:.6f} | {row['E_minus_F']:+.6f} | {row['E_minus_N']:+.6f} |")
        means = {arm: sum(row["scores"][arm]["mean"] for row in value["results"]) / 3 for arm in KINDS.values()}
        lines.append(f"| 三次搜索均值 | {means['N']:.6f} | {means['F_matched']:.6f} | {means['E_matched']:.6f} | {means['E_matched']-means['F_matched']:+.6f} | {means['E_matched']-means['N']:+.6f} |")
        for row in value["results"]:
            summary = row["matched_input_summary"]
            lines.extend(["", f"seed {row['seed']}：Champion 是初始 seed：{row['champion_is_initial_seed']}；程序 hash 与固定 seed 相同：{row['champion_program_matches_fixed_seed']}；F/E Specialist 相同输入对 {summary.get('identical_input_pairs')}/{summary.get('pair_count')}；有效非零且不同输入对 {summary.get('effective_nonzero_nonidentical_pairs')}。"])
            if summary.get("effective_nonzero_nonidentical_pairs") == 0:
                lines.append("该搜索没有形成有效组织差异输入，E−F 不能解释为组织规则进化收益。")
    lines.extend(["", "## 各 seed 轨迹", ""])
    for member in value["members"]:
        winner = member["winner"]
        lines.extend([f"### seed {member['seed']}", "",
            f"Champion：{winner.get('key')}；父节点：{winner.get('parent_id')}；源码 SHA-256：`{winner.get('program_sha256')}`。", "",
            "| 尝试 | 状态 | 父节点 | 候选 | 源码 SHA-256 | 与父代码相同 |",
            "|---|---|---|---|---|---|"])
        for attempt in member["attempts"]:
            lines.append(f"| {attempt['ordinal']} | {attempt.get('status')} | {attempt.get('parent_key')} | {attempt.get('candidate_key')} | `{attempt.get('candidate_program_sha256') or attempt.get('program_sha256')}` | {attempt.get('duplicate_parent_code')} |")
    lines.extend(["", "派生展示不修改实验方法、候选、原始证据或预算。模型服务存活、向量缓存增加与完成论文审稿均不等同效果提升；小规模已有 cohort 结果不支持统计显著性、严格未见测试或人工原料优于 AI 原料的结论。", ""])
    return "\n".join(lines)


def write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError("Monitoring output must not traverse symbolic links")
    fd, temporary = tempfile.mkstemp(prefix=".monitor-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--poll-seconds", type=float, default=30)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if not math.isfinite(args.poll_seconds) or not 0 < args.poll_seconds <= 60:
        parser.error("poll-seconds must be positive and at most 60")
    root = resolve_path(args.root)
    while True:
        try:
            value = sample(root)
            write_text(root / "monitoring/latest.json", json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            write_text(root / "monitoring/进度与结果.md", markdown(value))
        except Exception as error:
            value = {"protocol": "study-derived-monitor-v1", "status": "monitor_error",
                     "error_type": type(error).__name__, "reason": str(error), "observed_at": time.time()}
            write_text(root / "monitoring/latest.json", json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            write_text(root / "monitoring/进度与结果.md", "# 监控校验未通过\n\n" + str(error) + "\n\n未发布效果分数；原始实验不受此监控脚本修改。\n")
        print(json.dumps({key: value.get(key) for key in ("status", "stage", "active_seed", "observed_at")}), flush=True)
        if args.once or value["status"] in {"complete", "failed", "deadline", "monitor_error"}:
            return 0 if value["status"] in {"complete", "running", "awaiting_main"} else 2
        remaining = value.get("deadline_remaining_seconds")
        time.sleep(min(args.poll_seconds, max(0.01, remaining)) if remaining is not None else args.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
