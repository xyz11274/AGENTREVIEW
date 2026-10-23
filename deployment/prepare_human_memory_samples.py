"""Freeze scenario rules, inspect original fields, then select pending samples.

This tool never creates an admitted corpus or calls a model.  Reruns are allowed
only when all artifact bytes remain identical; use a new output root for changes.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.human_sampling import (
    ACCEPTANCE, BUILD, build_planning_pool, default_sampling_policy, load_catalog,
    scan_review_features, select_provisional_samples, stratum_key,
    normalize_planning_manifest,
)
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


def prepare(*, catalog, availability, inventory, raw_train, output_root, manifests=None,
            allow_planning_pool_revision=False, admission_quarantine=None):
    catalog, availability, inventory, raw_train = map(Path, (catalog, availability, inventory, raw_train))
    root = Path(output_root).resolve()
    availability_document = read_json(availability)
    quotas = {stratum_key(row): {ACCEPTANCE: row["proposed_offline_acceptance_40_quota"],
                               BUILD: row["proposed_train_build_125_quota"]}
              for row in availability_document["sampling_plan"]["quotas"]}
    if len(quotas) != 13 or sum(r[ACCEPTANCE] for r in quotas.values()) != 40 or sum(r[BUILD] for r in quotas.values()) != 125:
        raise ValueError("Production provisional quotas require13 strata and40/125 papers")
    if manifests is None:
        manifests = {f"{family}/{split}": REPO / "data" / family / split / "manifest.json"
                     for family in ("paired", "pilot-0930")
                     for split in ("build", "static", "rotating", "sealed_test")}
        manifests["historical-exposure"] = REPO / "data/provenance/historical-exposure.json"
        for split in ("build", "static", "rotating"):
            manifests[f"original/{split}"] = REPO / "data/original/manifest.json"
        manifests["original/coco_1300"] = REPO / "data/original/coco_1300/manifest.json"
    refs = {"catalog": catalog, "availability": availability, "inventory": inventory,
            "sampling_module": REPO / "AgentReview/agentreview/research_v2/human_sampling.py",
            "launcher": Path(__file__), **{"manifest:" + k: Path(v) for k, v in manifests.items()}}
    if admission_quarantine is not None:
        refs["admission_quarantine"] = Path(admission_quarantine)
    policy = default_sampling_policy(quotas)
    policy["planning_pool_revision_explicit"] = bool(allow_planning_pool_revision)
    policy["protected_scope_rule"] = "Every supplied scope is evaluation-protected except exact historical-exposure and scopes ending /build"
    policy["source_bindings"] = {key: {"path": str(path.resolve()), "sha256": file_sha256(path)}
                                 for key, path in sorted(refs.items())}
    policy["expected_raw_train_sha256"] = read_json(inventory)["files"]["train.jsonl"]["sha256"]
    # This write occurs before raw feature inspection or sample ranking.
    policy_path = atomic_write_json(root / "sampling-policy.json", policy, reject_symlink=True)
    catalog_rows = load_catalog(catalog)
    normalized_manifests = {key: normalize_planning_manifest(read_json(value), scope=key,
                                                            catalog_rows=catalog_rows)
                            for key, value in manifests.items()}
    pool = build_planning_pool(catalog_rows, normalized_manifests)
    if admission_quarantine is not None:
        decisions = read_json(admission_quarantine)
        if (decisions.get("protocol") != "human-source-admission-quarantine-v1"
                or decisions.get("test_only") is not False
                or not isinstance(decisions.get("records"), list)):
            raise ValueError("Admission quarantine requires explicit non-test documented decisions")
        excluded_ids = set()
        for decision in decisions["records"]:
            if (not isinstance(decision, dict) or decision.get("status") not in {"conflict", "unresolved"}
                    or not isinstance(decision.get("paper_id"), str)
                    or not isinstance(decision.get("reason"), str) or not decision["reason"].strip()
                    or not isinstance(decision.get("evidence"), list) or not decision["evidence"]):
                raise ValueError("Each quarantine entry requires a paper, reason and supporting evidence")
            for binding in decision["evidence"]:
                if set(binding) != {"path", "sha256"} or file_sha256(binding["path"]) != binding["sha256"]:
                    raise ValueError("Admission quarantine supporting bytes changed")
            excluded_ids.add(decision["paper_id"])
        quarantined_families = {row["known_family_key"] for row in pool["records"]
                                if set(row["known_component_paper_ids"]) & excluded_ids}
        retained = []
        for row in pool["records"]:
            if row["known_family_key"] in quarantined_families:
                pool["excluded"].append({"paper_id": row["paper_id"], "reasons": ["documented_source_admission_quarantine"]})
            else:
                retained.append(row)
        pool["records"] = retained
    measured_pool = {"paper_ids": len(pool["records"]),
                     "formal_review_candidates": sum(r["formal_review_candidates"] for r in pool["records"]),
                     "known_groups": len({r["known_family_key"] for r in pool["records"]})}
    if "primary_planning_pool" in availability_document:
        expected = availability_document["primary_planning_pool"]
        if not allow_planning_pool_revision and measured_pool != {"paper_ids": expected["pending_paper_ids"],
                                                                 "formal_review_candidates": expected["pending_reviews"],
                                                                 "known_groups": expected["known_link_groups"]}:
            raise ValueError("Current metadata pool differs from audited availability")
    features = scan_review_features(raw_train, pool["records"], policy,
                                    expected_sha256=policy["expected_raw_train_sha256"])
    if any(file_sha256(path) != policy["source_bindings"][key]["sha256"] for key, path in refs.items()):
        raise ValueError("Sampling metadata changed after the scenario policy was frozen")
    result = select_provisional_samples(pool["records"], features, policy)
    result["sampling_policy"] = {"path": str(policy_path), "sha256": file_sha256(policy_path)}
    result["raw_source_path"] = str(raw_train.resolve())
    result["planning_pool"] = measured_pool
    result["planning_pool_revision_explicit"] = bool(allow_planning_pool_revision)
    result["protected_inventory_record_counts"] = {scope: len(doc["records"])
                                                     for scope, doc in sorted(normalized_manifests.items())}
    atomic_write_json(root / "known-conflict-exclusions.json", {"admitted": False,
        "status": "known_links_only_full_family_audit_pending", "records": pool["excluded"]}, reject_symlink=True)
    result["feature_audit"] = {
        "papers_scanned": len(features["records"]),
        "papers_with_unknown_or_empty_reviews": sum(r["quarantined_review_count"] > 0 for r in features["records"].values()),
        "quarantined_review_count": sum(r["quarantined_review_count"] for r in features["records"].values()),
        "eligible_review_count": sum(r["eligible_review_count"] for r in features["records"].values()),
    }
    atomic_write_json(root / "provisional-samples.json", result, reject_symlink=True)
    # Compact, immutable evidence view; original review body text stays in train.
    feature_rows = [{"paper_id": pid, "line": row["line"], "record_sha256": row["record_sha256"],
                     **row["features"], "eligible_review_count": row["eligible_review_count"],
                     "quarantined_review_count": row["quarantined_review_count"],
                     "max_paragraph_codepoints": row["max_paragraph_codepoints"]}
                    for pid, row in sorted(features["records"].items())]
    atomic_write_json(root / "pool-feature-statistics.json", {
        "policy_sha256": value_sha256(policy), "raw_source_sha256": features["raw_source_sha256"],
        "feature_counts": {name: sum(bool(r[name]) for r in feature_rows)
                           for name in features["records"][feature_rows[0]["paper_id"]]["features"]},
        "rows": feature_rows,
    }, reject_symlink=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    base = REPO / "docs/data-audits/openreview-20261023"
    parser.add_argument("--catalog", type=Path, default=base / "paper-catalog.csv")
    parser.add_argument("--availability", type=Path, default=base / "human-memory-sampling-availability.json")
    parser.add_argument("--inventory", type=Path, default=base / "inventory.json")
    parser.add_argument("--raw-train", type=Path, default=Path("/data/xyj/shengao/OpenReview/train.jsonl"))
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--allow-planning-pool-revision", action="store_true",
                        help="Explicitly record a new planning pool after expanding protected inventories; never admits it")
    parser.add_argument("--admission-quarantine", type=Path,
                        help="Bound documented conflict/unresolved decisions; rerun the frozen selection rule, never hand-pick replacements")
    args = parser.parse_args()
    result = prepare(**vars(args))
    print(json.dumps({"status": result["status"], "admitted": result["admitted"],
                      "cohort_sizes": {k: len(v) for k, v in result["cohorts"].items()},
                      "scenario_coverage": result["acceptance_scenario_coverage"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
