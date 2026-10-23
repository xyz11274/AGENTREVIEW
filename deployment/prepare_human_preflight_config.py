"""Concrete non-launching human configuration and conservative experiment budget."""
from __future__ import annotations
import argparse
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))
from agentreview.research_v2.experiment_protocol import pending_human_experiment_template
from agentreview.research_v2.human_organization import SEED_PATH
from agentreview.research_v2.human_review_source import load_verified_corpus
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json


def ref(path):
    return {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}


def experiment_budget(*, static=5, rotating=10, final=20, attempts=3,
                      specialist_output=4096, meta_output=8192, request_sends=2):
    base = {"initial_F_and_N_static": 2 * static, "new_candidate_static": attempts * static,
            "parent_rotating_feedback": attempts * rotating, "final_N_F_E": 3 * final}
    paper_reviews = sum(base.values())
    repair_extra = attempts * static
    maximum_papers = paper_reviews + repair_extra
    specialists, meta = maximum_papers * 5, maximum_papers
    return {"evaluation_papers": {"static": static, "rotating": rotating, "final": final,
                "unique_evaluation_papers": static + rotating + final},
            "human_build_papers": 125, "real_text_contract_acceptance_papers": 40,
            "new_candidate_attempts_excluding_seed": attempts,
            "failed_candidates_consume_attempt": True,
            "paper_review_invocations_without_candidate_repairs": base,
            "total_paper_review_invocations_without_candidate_repairs": paper_reviews,
            "base_specialist_logical_requests": paper_reviews * 5,
            "base_meta_logical_requests": paper_reviews,
            "candidate_code_repair_limit_each": 1, "overall_repair_or_rerun_limit": 0,
            "candidate_repair_extra_paper_review_upper_bound": repair_extra,
            "maximum_specialist_logical_requests": specialists, "maximum_meta_logical_requests": meta,
            "maximum_reflection_logical_requests_including_repairs": attempts * 2,
            "maximum_generation_logical_requests_excluding_coco": specialists + meta + attempts * 2,
            "maximum_actual_generation_sends_excluding_coco": (specialists + meta + attempts * 2) * request_sends,
            "actual_send_limit_per_logical_request": request_sends,
            "retry_eligibility": "temporary transport/service errors only; interrupted unknown outcome fails closed",
            "fixed_output_tokens": {"specialist": specialist_output, "meta": meta_output, "reflection": None},
            "review_output_tokens_upper_bound_without_retry": specialists * specialist_output + meta * meta_output,
            "review_output_tokens_upper_bound_with_send_limit": request_sends * (specialists * specialist_output + meta * meta_output),
            "reflection_output_token_total": "unknown until separate reflection allowance is frozen",
            "input_token_total": "unknown until complete per-stage requests are materialized",
            "coco_logical_request_total": "unknown; depends on actual extracted/classified opinions and reference comparisons",
            "coco_output_allowance_per_call": {"split": 32768, "classify": 12288, "judge": 32768},
            "coco_semantics": "unchanged official request settings; fresh model/source/runtime identity still required",
            "embedding_cold_fixed_plan": "S unique exact encoding inputs; separately report query cache inputs and each E plan",
            "all_monetary_prices": "unknown", "total_monetary_budget": "unknown",
            "budget_interpretation": "Conservative invocation ceilings, not executed calls or a monetary authorization"}


def prepare(*, corpus_path, source_status, output_path, budget_path):
    corpus = load_verified_corpus(corpus_path)
    cohort_root = REPO / "data/human-preflight-20261023"
    build = {}
    for source in corpus["sources"]:
        identity = {key: list(value) if isinstance(value, tuple) else value
                    for key, value in source["paper_identity"].items()}
        build[source["paper_id"]] = {**identity, "source_partition": "build", "assets": {}}
    manifest_path = atomic_write_json(cohort_root / "build/manifest.json", {
        "protocol": "shared-memory-split-v1", "split": "build", "records": list(build.values()),
        "source_corpus": ref(corpus_path), "paper_body_asset_policy": "optional; no fabricated full-text hashes"}, reject_symlink=True)
    splits = {name: ref(cohort_root / name / "manifest.json") for name in ("static", "rotating", "sealed_test")}
    splits["build"] = ref(manifest_path)
    audit_path = atomic_write_json(cohort_root / "family-audit.json", {
        "status": "complete", "method": "documented Codex metadata evidence review; exact raw provenance and protected full evaluation inventory",
        "split_manifest_sha256": {name: binding["sha256"] for name, binding in splits.items()},
        "source_admission": ref(source_status),
        "evaluation_family_review": ref(REPO / "docs/data-audits/human-preflight-20261023/source-admission-v1/evaluation-35-family-review.json"),
        "limitations": "Metadata-backed family resolution is not proof against all unobserved research relationships"}, reject_symlink=True)
    config = pending_human_experiment_template()
    config.update(experiment_id="human-preflight-20261023", status="pending", splits=splits)
    config["memory_source"].update(corpus=ref(corpus_path), corpus_id=corpus["corpus_id"],
        vector_cache_root=str(REPO.parent / ".human-formal-vector-cache-20261023"))
    config["initial_memory_programs"] = {"human-rule-field-paragraph-v1": ref(SEED_PATH)}
    config["non_memory_conditions"].update(final_mode="meta", s2_mode="frozen", review_policy_program=ref(SEED_PATH))
    config["output_budgets"] = {"specialist": 4096, "meta": 8192, "reflection": None}
    config["human_comparison"]["output_tokens"] = 4096
    config["model"].update(temperature=0.0, enable_thinking=False)
    config["evolution"].update(attempts=3, rotating_sample_size=10, random_seed=20261023,
                                parent_temperature=1.0)
    config["failure_policy"].update(candidate_repairs=1, round_repairs=0, candidate_failures=3, request_attempts=2)
    config["deduplication"]["family_audit"] = ref(audit_path)
    config["historical_exposure_manifests"] = [ref(REPO / "data/provenance/historical-exposure.json")]
    config["evaluation_design"] = {"historical_overlap_policy": "retain-label-no-test-feedback",
        "strictly_unseen_claim": False, "test_feedback_to_search": False, "all_arms_frozen_before_final": True,
        "original_evaluation_basis": splits["sealed_test"],
        "historical_use_annotations": ref(REPO / "data/provenance/historical-use-annotations.json")}
    config["evidence_status"].update(source_admission="passed", embedding_runtime="observed_two_inputs_formal_identity_pending",
        real_40_paper_acceptance="source_passed_text_contract_running_test_encoder_only",
        real_review_and_coco="not_started_no_launch_authorization", api_metering="failed_InvalidSubscription_no_usage")
    config["preflight_evidence"] = {
        "source_admission": ref(source_status),
        "generation_observations": ref(REPO / "docs/validation/human-preflight-20261023/generation/summary.json"),
        "embedding_observations": ref(REPO / "docs/validation/human-preflight-20261023/embedding/summary.json"),
        "api_contract_documents": ref(REPO / "docs/validation/human-preflight-20261023/api-contract-evidence.json")}
    config["configuration_design_choices"] = {
        "approved": ["static5/rotating10/final20", "3 new candidate attempts excluding seed", "one code repair per candidate",
                     "zero whole-round repairs/reruns", "at most2 sends transient only", "Specialist4096/Meta8192"],
        "new_explicit_design_values_not_measurements": {"random_seed": 20261023, "parent_temperature": 1.0,
                     "temperature": 0.0, "enable_thinking": False},
        "model_capacity_status": "declared capability supported by API documentation; live complete-request calibration failed"}
    budget = experiment_budget()
    budget["callgraph_sources"] = [ref(REPO / "AgentReview/agentreview/research_v2" / name) for name in (
        "shared_evolution.py", "shared_experiment.py", "experiment_requests.py", "failure_policy.py")]
    budget["actual_this_round_formal_experiment_calls"] = 0
    budget_ref = atomic_write_json(budget_path, budget, reject_symlink=True)
    config["planned_budget"] = ref(budget_ref)
    config["launch_blockers"] = [
        "Five generation prechecks failed HTTP400 InvalidSubscription; no API usage/reasoning calibration or injection observation",
        "Embedding service computation identity cannot yet be independently attested (source/attention/provider mismatch)",
        "Separate Mstar reflection output allowance is not frozen",
        "Fresh formal CoCo model/source/runtime configuration and corpus/query capacity sizing must be bound",
        "Frozen S2 four-partition derived view is being audited; must be bound before readiness",
        "40 admitted-original text contract receipt and final regression must be bound after completion",
    ]
    return atomic_write_json(output_path, config, reject_symlink=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-path", type=Path, required=True)
    parser.add_argument("--source-status", type=Path, required=True)
    parser.add_argument("--output-path", type=Path, required=True)
    parser.add_argument("--budget-path", type=Path, required=True)
    print(prepare(**vars(parser.parse_args())))
