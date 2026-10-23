"""Bounded single-paper engineering acceptance; never starts an MSTAR search."""
from pathlib import Path
import argparse
import os
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))
from agentreview.research_v2.io import atomic_write_json, read_json
from agentreview.research_v2.shared_experiment import APISharedBackend, binding, bound, runtime_identity
from agentreview.research_v2.experiment_protocol import load_experiment_protocol
from agentreview.research_v2.runtime_limits import initialize_run_budget


def require_services(scoring):
    import httpx
    with httpx.Client(trust_env=False, timeout=3) as http:
        for role in ("split", "classify"):
            service = scoring["services"][role]
            url = service["base_url"].removesuffix("/v1")
            http.get(url + "/health").raise_for_status()
            models = http.get(service["base_url"] + "/models")
            models.raise_for_status()
            if service["model"] not in [v["id"] for v in models.json()["data"]]:
                raise ValueError(f"{role}: actual served model differs from frozen configuration")


def run(protocol_path, root, *, frozen_input=None):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    protocol = load_experiment_protocol(protocol_path)
    if protocol.document["implementation"]["runtime"] != runtime_identity():
        raise ValueError("Engineering acceptance requires its frozen runtime sources")
    scoring = read_json(bound(protocol.document["scoring_config"]))
    state_path = root / "acceptance-state.json"
    try:
        require_services(scoring)
    except Exception as exc:
        atomic_write_json(state_path, {"status": "blocked_resources", "phase": "service_preflight",
            "protocol": binding(protocol_path), "error": f"{type(exc).__name__}: {exc}",
            "http_model_dispatches": 0, "formal_started": False, "at": time.time()}, immutable=False)
        raise
    spec = protocol.document["runtime_budget"]
    budget = initialize_run_budget(spec, root)
    os.environ["AGENTREVIEW_CALL_BUDGET"] = str(budget)
    os.environ["AGENTREVIEW_REQUEST_WALL_SECONDS"] = str(spec["request_wall_seconds"])
    os.environ["AGENTREVIEW_TELEMETRY_ROOT"] = str(root / "telemetry")
    host = APISharedBackend(protocol=protocol, output_root=root / "host")
    host.preflight()
    state = {"status": "running", "protocol": binding(protocol_path), "phase": "single_paper",
             "formal_started": False, "mstar_search_started": False, "started_at": time.time()}
    atomic_write_json(state_path, state, immutable=False)
    try:
        if frozen_input is not None:
            from agentreview.research_v2.development_coco import evaluate_final_reviews
            inputs = read_json(frozen_input)
            result = evaluate_final_reviews(review_manifest_path=bound(inputs["reviews"]),
                reference_manifest_path=bound(inputs["reference"]), scoring_config_path=bound(protocol.document["scoring_config"]),
                output_root=root / "frozen-score", partition=inputs["partition"], run_id=protocol.document["experiment_id"],
                candidate_id="frozen-service-regression", evaluation_epoch=0,
                candidate_identity={"frozen_inputs": binding(frozen_input), "runtime": runtime_identity()}, purpose="development")
            atomic_write_json(root / "frozen-score-result.json", result)
        else:
            candidate = host.seed("vector_search")
            recipe = {"key": "integration-vector_search", "candidate": candidate, "kind": "seed", "split": "static",
                      "paper_ids": [row["paper_id"] for row in protocol.records("static")], "memory_enabled": True}
            if len(recipe["paper_ids"]) != 1 or len(protocol.records("build")) != 1:
                raise ValueError("This launcher requires exactly one exposed build and evaluation paper")
            result = host.assess(recipe, epoch=0)
            host.validate(result, recipe=recipe, epoch=0)
            atomic_write_json(root / "single-paper-result.json", result)
            # Fresh host means fresh role sandboxes and memory restores. Completed
            # scoring receipts must be reused without a second billed dispatch.
            before = read_json(budget)
            if host.embedding_client is not None and hasattr(host.embedding_client, "close"):
                host.embedding_client.close()
            restored = APISharedBackend(protocol=protocol, output_root=root / "host")
            replay = restored.assess(recipe, epoch=0)
            restored.validate(replay, recipe=recipe, epoch=0)
            if replay != result or read_json(budget) != before:
                raise ValueError("Restoration changed completed evidence or duplicated billed dispatches")
            if restored.embedding_client is not None and hasattr(restored.embedding_client, "close"):
                restored.embedding_client.close()
            state["zero_http_completed_replay"] = True
        state.update(status="complete", phase="verified", call_budget=read_json(budget))
    except BaseException as exc:
        state.update(status="incomplete", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        state["finished_at"] = time.time()
        atomic_write_json(state_path, state, immutable=False)
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--frozen-input", type=Path)
    args = parser.parse_args()
    spec = read_json(args.protocol)["runtime_budget"]
    # The existing production supervisor imposes the cohort wall deadline too.
    if os.getenv("AGENTREVIEW_THROUGHPUT_SUPERVISED") != "1":
        from run_budgeted_0930 import supervise
        protocol = load_experiment_protocol(args.protocol)
        try:
            require_services(read_json(bound(protocol.document["scoring_config"])))
        except Exception:
            run(args.protocol, args.output_root, frozen_input=args.frozen_input)
            raise
        budget = initialize_run_budget(spec, args.output_root)
        os.environ["AGENTREVIEW_THROUGHPUT_SUPERVISED"] = "1"
        command = [sys.executable, "-s", "-B", "-u", str(Path(__file__).resolve()), *sys.argv[1:]]
        value = supervise(command, root=args.output_root, budget_path=budget)
        raise SystemExit(0 if value["status"] == "complete" else 2)
    value = run(args.protocol, args.output_root, frozen_input=args.frozen_input)
    print({"status": value["status"], "root": str(args.output_root)}, flush=True)
