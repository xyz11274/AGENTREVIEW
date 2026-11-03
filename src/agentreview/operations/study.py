"""Prepare, freeze, run and inspect the prespecified human-memory study.

Preparation never sends generation requests. Freeze requires real calibration,
observed remote identities and the original CoCo source/model closure. Run
completes all three development searches before opening any final-test assets.
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time

from agentreview.research_v2.paths import resolve_path

from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256
from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.experiment_protocol import pending_human_experiment_template, load_experiment_protocol
from agentreview.research_v2.shared_experiment import (
    binding, bound, runtime_identity, generation_identity, APISharedBackend,
    run_shared_experiment, run_shared_final_test, validate_study_freeze,
)
from agentreview.research_v2.human_organization import SEED_PATH
from agentreview.research_v2.redact_errors import exception_diagnostic
from .configuration import load_model_config, load_credential, executable_path, load_runtime_config

SEEDS = [0, 1000, 2000]
DEFAULT_STUDY = Path("configs/study.json")


def resolve(path):
    return resolve_path(path)


def placeholders(value):
    result = []
    def visit(item, prefix):
        if isinstance(item, dict):
            for key, child in item.items():
                visit(child, f"{prefix}.{key}" if prefix else key)
        elif isinstance(item, list):
            for index, child in enumerate(item):
                visit(child, f"{prefix}[{index}]")
        elif isinstance(item, str) and ("__FILL" in item or "<FILL" in item):
            result.append(prefix)
    visit(value, "")
    return result


def load_study(path):
    value = read_json(path)
    if value.get("protocol") != "human-three-search-study-v1":
        raise ValueError("This study requires the explicit human-three-search-study-v1 configuration")
    if value.get("random_seeds") != SEEDS or value.get("candidate_attempts_per_search") != 3:
        raise ValueError("This study prespecifies seeds 0/1000/2000 and three new candidates per search")
    if (value.get("s2_mode") != "off" or value.get("all_searches_frozen_before_any_test") is not True
            or value.get("never_select_a_run_by_test_score") is not True):
        raise ValueError("Retain matched S2-off conditions and all-search freeze before final evaluation")
    return value


def readiness(study):
    blockers = ["Unfilled study field: " + key for key in placeholders(study)]
    paths = {
        "data_receipt": study["data_receipt"], "model_config": study["model_config"],
        "token_accounting_admission": study["token_accounting_admission"],
        "embedding_identity": study["embedding_identity"],
        "remote_services": study["scoring"]["remote_services"],
    }
    model_path = None
    for key, raw in paths.items():
        if not placeholders(raw):
            try:
                path = resolve(raw)
            except ValueError as exc:
                blockers.append(key + ": " + str(exc))
            else:
                if key == "model_config":
                    model_path = path
                if not path.is_file():
                    blockers.append("Missing " + key + " file: " + str(path))
    if model_path is not None and model_path.is_file():
        model_document = read_json(model_path)
        blockers.extend("Unfilled model field: " + key for key in placeholders(model_document))
    return {"protocol": "human-study-readiness-v1", "status": "blocked" if blockers else "inputs_present_unverified",
            "blockers": blockers, "formal_started": False,
            "limits": "File presence is not token, service, model, or experimental acceptance"}


def data_inputs(study):
    receipt_path = resolve(study["data_receipt"])
    receipt = read_json(receipt_path)
    if (receipt.get("status") != "localized_inputs_verified"
            or receipt.get("counts") != {"build": 125, "reviews": 470, "static": 5, "rotating": 10, "sealed_test": 20}):
        raise ValueError("Use the verified, unchanged 125/470/5/10/20 local human input closure")
    for ref in [receipt["corpus"], receipt["deduplication"]["family_audit"],
                *receipt["splits"].values(), *receipt["historical_exposure_manifests"]]:
        bound(ref)
    return receipt


def make_protocol(study, receipt, seed, model):
    root = resolve(study["output_root"])
    value = pending_human_experiment_template()
    value.update(experiment_id=study["study_id"] + f"-seed-{seed}", status="pending",
                 model=model, splits=copy.deepcopy(receipt["splits"]),
                 deduplication=copy.deepcopy(receipt["deduplication"]),
                 historical_exposure_manifests=copy.deepcopy(receipt["historical_exposure_manifests"]),
                 evaluation_design=copy.deepcopy(receipt["evaluation_design"]),
                 output_budgets=copy.deepcopy(study["output_budgets"]))
    value["memory_source"].update(
        corpus={key: receipt["corpus"][key] for key in ("path", "sha256")},
        corpus_id=receipt["corpus"]["corpus_id"], vector_cache_root=str(root / "human-vector-cache"))
    value["initial_memory_programs"] = {"human-rule-field-paragraph-v1": binding(SEED_PATH)}
    value["non_memory_conditions"].update(final_mode="meta", s2_mode="off", frozen_s2={},
                                           review_policy_program=binding(SEED_PATH))
    value["evolution"].update(attempts=3, rotating_sample_size=10, random_seed=seed,
                               parent_temperature=1.0, random_streams_protocol="sha256-separated-python-random-v1",
                               detailed_reflection_cases=1)
    value["failure_policy"].update(candidate_repairs=1, round_repairs=0, candidate_failures=3, request_attempts=2)
    value["human_comparison"]["output_tokens"] = study["output_budgets"]["specialist"]
    value["study"] = {"study_id": study["study_id"], "random_seeds": SEEDS,
                       "freeze_manifest": str(root / "all-searches-frozen.json")}
    value["claim_scope"] = study["claim_scope"]
    value["s2_decision"] = study["s2_decision"]
    return value


def prepare(study_path):
    study = load_study(study_path)
    receipt = data_inputs(study)
    root = resolve(study["output_root"])
    model_path = resolve(study["model_config"])
    model = read_json(model_path) if model_path.is_file() else read_json(resolve("configs/model.example.json"))
    for seed in SEEDS:
        atomic_write_json(root / "pending" / f"seed-{seed}.protocol.pending.json",
                          make_protocol(study, receipt, seed, model), reject_symlink=True, immutable=False)
    result = {**readiness(study), "status": "prepared_pending", "study": binding(study_path),
              "data": binding(resolve(study["data_receipt"])), "counts": receipt["counts"],
              "pending_protocols": [str(root / "pending" / f"seed-{seed}.protocol.pending.json") for seed in SEEDS]}
    atomic_write_json(root / "readiness.json", result, reject_symlink=True, immutable=False)
    return result


def observed_embedding(study):
    from agentreview.research_v2.embedding_single_lane import RemoteSingleLaneEmbedding
    observed = read_json(resolve(study["embedding_identity"]))
    service = {"url": study["embedding_service_url"], "timeout_seconds": study["embedding_timeout_seconds"],
               "fingerprint": observed["fingerprint"], "human_compute_identity": observed["human_compute_identity"]}
    client = RemoteSingleLaneEmbedding(service=service)
    client.close()
    return service


def scoring_config(study, model, path):
    from agentreview.research_v2.development_coco import materialize_scoring_config, _validate_config
    from agentreview.research_v2.ssh_service import ssh_service_ready
    config = study["scoring"]
    # Resolving a venv's Python symlink changes sys.prefix and its packages.
    python = executable_path(config["python_executable"])
    services = {stage: copy.deepcopy(config[stage]) for stage in ("split", "classify")}
    for service in services.values():
        if "model_root" in service:
            service["model_root"] = str(resolve(service["model_root"]))
    services["judge"] = replace(model, enable_thinking=True, reasoning_effort="high").protocol_config()
    with tempfile.TemporaryDirectory(prefix="human-scoring-") as directory:
        value = materialize_scoring_config(
            coco_root=resolve(config["coco_root"]), python_executable=python.absolute(),
            output_path=Path(directory) / "scoring.json", services=services,
            bert_score_model_root=resolve(config["bert_score_model_root"]), hf_home=resolve(config["hf_home"]),
            timeout_seconds=config["timeout_seconds"], max_stage_attempts=config["max_stage_attempts"])
    remote = load_runtime_config(config["remote_services"])
    if remote.get("status") != "ready":
        raise ValueError("Remote CoCo model/process/guard identity receipt is not ready")
    remote_services = remote.get("services", remote)
    for stage in ("split", "classify"):
        value["services"][stage]["ssh"] = copy.deepcopy(remote_services[stage]["ssh"])
        ssh_service_ready(value["services"][stage])
    value["judge_substitution"] = {
        "original_model": "GPT-5-Mini", "replacement_model": model.model,
        "expected_response_model": model.response_model,
        "preserved": "Original trained Split/Classify weights, prompts, parsers, recovery, classification and scoring",
        "comparability": "CoCo with explicitly substituted DeepSeek Judge; not original-paper Judge scores"}
    value["config_id"] = value_sha256({key: item for key, item in value.items() if key != "config_id"})
    _validate_config(value)
    atomic_write_json(path, value, reject_symlink=True)
    return binding(path)


def freeze(study_path):
    from agentreview.research_v2.human_token_admission import validate_token_admission
    from agentreview.research_v2.runtime_limits import validate_run_budget
    study = load_study(study_path)
    ready = readiness(study)
    if ready["blockers"]:
        raise ValueError("Freeze refused: " + "; ".join(ready["blockers"]))
    model = load_model_config(resolve(study["model_config"]))
    if model.model != "deepseek-v4.1-flash":
        raise ValueError("This study freezes the requested deepseek-v4.1-flash evolution model")
    validate_run_budget(study["runtime_budget"])
    for stage, amount in study["output_budgets"].items():
        if type(amount) is not int or not 0 < amount <= model.max_output_tokens:
            raise ValueError("Explicit finite independent output allowance required for " + stage)
    admission = binding(resolve(study["token_accounting_admission"]))
    validate_token_admission(admission, model)
    receipt = data_inputs(study)
    service = observed_embedding(study)
    root = resolve(study["output_root"])
    frozen_path = root / "study.frozen.json"
    if frozen_path.exists():
        validate_frozen(frozen_path)
        previous = read_json(frozen_path)
        if previous["source_study"] != binding(study_path):
            raise ValueError("Existing study freeze belongs to another configuration; use a new study output root")
        return {"status": "frozen_existing_verified", "study": binding(frozen_path)}
    config_ref = scoring_config(study, model, root / "frozen/scoring.frozen.json")
    members = []
    for seed in SEEDS:
        document = make_protocol(study, receipt, seed, model.protocol_config())
        document.update(status="frozen", scoring_config=config_ref, token_accounting_admission=admission)
        document["embedding"] = {
            "provider": "qwen3_embedding", "model": service["human_compute_identity"]["model_id"],
            "revision": service["human_compute_identity"]["model_revision"],
            "cache_path": str(root / f"runs/seed-{seed}/embedding-unused.sqlite3"), "device": "remote",
            "human_compute_identity": service["human_compute_identity"], "remote_single_lane_service": service}
        document["implementation"] = {"runtime": runtime_identity(), "launcher": binding(__file__)}
        protocol_path = root / f"frozen/seed-{seed}.protocol.frozen.json"
        with tempfile.TemporaryDirectory(prefix="human-protocol-") as directory:
            candidate = atomic_write_json(Path(directory) / "candidate.json", document)
            protocol = load_experiment_protocol(candidate)
        atomic_write_json(protocol_path, protocol.document, reject_symlink=True)
        actual = load_experiment_protocol(protocol_path)
        APISharedBackend(protocol=actual, output_root=root / f"preflight/seed-{seed}").preflight()
        members.append({"seed": seed, "protocol": binding(protocol_path),
                        "run_root": str(root / f"runs/seed-{seed}")})
    frozen = {**study, "status": "frozen", "source_study": binding(study_path),
              "data_binding": binding(resolve(study["data_receipt"])), "searches": members,
              "model_config_binding": binding(resolve(study["model_config"])),
              "implementation": {"runtime": runtime_identity(), "launcher": binding(__file__)},
              "generation_identity": generation_identity(), "scoring_config": config_ref,
              "observed_embedding": binding(resolve(study["embedding_identity"]))}
    frozen["study_sha256"] = value_sha256(frozen)
    atomic_write_json(frozen_path, frozen, reject_symlink=True)
    return {"status": "frozen", "study": binding(frozen_path), "formal_started": False}


def validate_frozen(path):
    from agentreview.research_v2.runtime_limits import validate_run_budget
    study = load_study(path)
    if (study.get("status") != "frozen" or study.get("study_sha256") != value_sha256(
            {key: item for key, item in study.items() if key != "study_sha256"})):
        raise ValueError("Run requires the unchanged complete study freeze")
    bound(study["source_study"])
    bound(study["implementation"]["launcher"])
    for key in ("data_binding", "model_config_binding", "observed_embedding", "scoring_config"):
        bound(study[key])
    if (study["implementation"]["runtime"] != runtime_identity()
            or study["generation_identity"] != generation_identity()):
        raise ValueError("Frozen study runtime or generator changed")
    validate_run_budget(study["runtime_budget"])
    protocols = [load_experiment_protocol(bound(member["protocol"])) for member in study["searches"]]
    if [protocol.document["evolution"]["random_seed"] for protocol in protocols] != SEEDS:
        raise ValueError("A frozen study cannot omit or reorder an independent search")
    if any(protocol.document["splits"] != protocols[0].document["splits"] for protocol in protocols):
        raise ValueError("Every search must retain the identical frozen cohort")
    return study, protocols


def verify_live_scoring(protocol):
    from agentreview.research_v2.development_coco import _validate_config
    from agentreview.research_v2.ssh_service import ssh_service_ready
    scoring = read_json(bound(protocol.document["scoring_config"]))
    _validate_config(scoring)
    for stage in ("split", "classify"):
        if "ssh" not in scoring["services"][stage]:
            raise ValueError("CoCo requires the observed owned SSH transport")
        ssh_service_ready(scoring["services"][stage])


def run(study_path):
    from agentreview.research_v2.runtime_limits import initialize_run_budget
    from .processes import process_start_ticks
    study, protocols = validate_frozen(study_path)
    for protocol in protocols:
        load_credential(resolve(study["credential_env_file"]), protocol.document["model"]["api_key_env"])
    observed_embedding(study)
    verify_live_scoring(protocols[0])
    root = resolve(study["output_root"])
    root.mkdir(parents=True, exist_ok=True)
    state_path = root / "study-state.json"
    with (root / "study.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        budget = initialize_run_budget(study["runtime_budget"], root)
        os.environ["AGENTREVIEW_CALL_BUDGET"] = str(budget)
        os.environ["AGENTREVIEW_REQUEST_WALL_SECONDS"] = str(study["runtime_budget"]["request_wall_seconds"])
        state = {"status": "running", "stage": "development", "study": binding(study_path),
                 "pid": os.getpid(), "process_start_ticks": process_start_ticks(os.getpid()),
                 "started_at": time.time(), "searches": {}, "final": {}, "call_budget_path": str(budget)}
        def save():
            state["updated_at"] = time.time()
            atomic_write_json(state_path, state, reject_symlink=True, immutable=False)
        save()
        try:
            systems = []
            for member, protocol in zip(study["searches"], protocols):
                state.update(stage="development", seed=member["seed"])
                save()
                run_root = Path(member["run_root"])
                result = run_shared_experiment(protocol_path=protocol.path, output_root=run_root / "search")
                state["searches"][str(member["seed"])] = {"status": result["status"], "winner": result.get("winner")}
                save()
                if result["status"] not in {"complete", "ended"} or not result.get("winner"):
                    state.update(status="stopped_incomplete", reason="Development has no valid terminal frozen winner")
                    return state
                systems.append({"seed": member["seed"], "protocol": member["protocol"],
                                "frozen_system": binding(run_root / "search/winner.json")})
            gate_path = Path(protocols[0].document["study"]["freeze_manifest"])
            atomic_write_json(gate_path, {"protocol": "three-search-freeze-v1", "status": "all_frozen",
                "random_seeds": SEEDS, "generation_identity": generation_identity(), "systems": systems}, reject_symlink=True)
            for protocol in protocols:
                validate_study_freeze(protocol)
            state["all_searches_freeze"] = binding(gate_path)
            for member, protocol in zip(study["searches"], protocols):
                state.update(stage="final_test", seed=member["seed"])
                save()
                run_root = Path(member["run_root"])
                result = run_shared_final_test(protocol_path=protocol.path, output_root=run_root / "final",
                                               frozen_system_path=run_root / "search/winner.json")
                state["final"][str(member["seed"])] = {"status": result["status"],
                    "receipt": binding(run_root / "final/final-test.json")}
                save()
                if result["status"] != "complete":
                    state.update(status="stopped_incomplete", reason="Final cohort lacks complete receipts")
                    return state
            state.update(status="complete", stage="finished_all_prespecified_searches")
            return state
        except BaseException as exc:
            state.update(status="failed", error=exception_diagnostic(exc))
            raise
        finally:
            save()


def status(study_path):
    from .processes import effective_status
    study = load_study(study_path)
    root = resolve(study["output_root"])
    state_path = root / "study-state.json"
    result = {"study": str(study_path), "readiness": readiness(study),
              "frozen_study_present": (root / "study.frozen.json").is_file(),
              "formal_started": state_path.is_file()}
    if state_path.is_file():
        result["state"] = effective_status(read_json(state_path))
    result["members"] = []
    for seed in SEEDS:
        member = {"seed": seed}
        for name, relative in (("development", "search/search.json"), ("final", "final/final-test.json")):
            path = root / f"runs/seed-{seed}" / relative
            member[name] = read_json(path).get("status") if path.is_file() else "not_started"
        result["members"].append(member)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "freeze", "run", "status"))
    parser.add_argument("--study", type=Path, default=DEFAULT_STUDY)
    args = parser.parse_args()
    try:
        result = {"prepare": prepare, "freeze": freeze, "run": run, "status": status}[args.action](resolve(args.study))
    except Exception as exc:
        print(json.dumps({"status": "refused", "action": args.action, "error": exception_diagnostic(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if args.action != "run" or result["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
