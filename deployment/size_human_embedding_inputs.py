"""Audit every planned unique original input with the observed Qwen tokenizer.

Zero encodings and zero network requests. Service-format sizing is separate
from formal admission of the current remote executable/attention identity.
"""
from __future__ import annotations
import argparse
from collections import Counter
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json
from agentreview.research_v2.human_review_source import text_sha256


def size(*, plan_path, tokenizer_path, tokenizer_sha256, observation_path, output_path, capacity=2048):
    from tokenizers import Tokenizer
    plan = read_json(plan_path)
    binding = plan["source_corpus"]
    if file_sha256(binding["path"]) != binding["sha256"]:
        raise ValueError("Plan corpus bytes changed")
    if file_sha256(tokenizer_path) != tokenizer_sha256:
        raise ValueError("Observed embedding tokenizer bytes changed")
    observation = read_json(observation_path)
    health = observation.get("health", {})
    if (health.get("config_sha256", {}).get("tokenizer.json") != tokenizer_sha256
            or health.get("max_input_tokens") != capacity
            or health.get("embedding_terminal_token") != "<|endoftext|>"
            or health.get("embedding_terminal_token_id") != 151643):
        raise ValueError("Tokenizer/capacity/terminal format differs from actual observed service")
    corpus = read_json(binding["path"])
    if corpus.get("status") != "admitted" or corpus.get("corpus_id") != plan["corpus_id"]:
        raise ValueError("Sizing requires the exact formally admitted plan corpus")
    sources = {source["source_id"]: source for source in corpus["sources"]}
    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    inputs = {}
    for item in plan["plans"]:
        source = sources[item["source_id"]]
        text = source["fields"][item["field"]][item["start"]:item["end"]]
        if text_sha256(text) != item["text_sha256"] or source["source_sha256"] != item["source_sha256"]:
            raise ValueError("Plan span differs from frozen original corpus")
        inputs.setdefault(text.encode(), []).append(item["item_id"])
    expected = {row["text_utf8_sha256"] for row in plan["unique_inputs"]}
    if ({text_sha256(raw.decode()) for raw in inputs} != expected
            or len(inputs) != plan["unique_embedding_inputs_S"]):
        raise ValueError("Unique planned encoding input identities differ")
    counts = []
    for raw, ids in sorted(inputs.items()):
        body = len(tokenizer.encode(raw.decode(), add_special_tokens=False).ids)
        total = body + 1
        counts.append({"input_utf8_sha256": text_sha256(raw.decode()), "utf8_bytes": len(raw),
                       "base_tokens": body, "terminal_token_upper_bound": 1,
                       "observed_format_tokens_upper_bound": total, "fits_capacity": total <= capacity,
                       "plan_item_ids": ids})
    totals = sorted(row["observed_format_tokens_upper_bound"] for row in counts)
    histogram = Counter("0-256" if n <= 256 else "257-512" if n <= 512 else
                        "513-1024" if n <= 1024 else "1025-2048" if n <= 2048 else ">2048"
                        for n in totals)
    ref = lambda path: {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}
    result = {"protocol": "human-observed-embedding-format-sizing-v1", "status": "sized_not_formal_compute_admission",
        "plan": ref(plan_path), "observed_identity": ref(observation_path), "tokenizer": ref(tokenizer_path),
        "launcher": ref(__file__),
        "input_format": "exact UTF-8 original text; add_special_tokens=False plus at most one observed terminal token",
        "capacity": capacity, "unique_inputs_S": len(counts), "total_base_tokens": sum(r["base_tokens"] for r in counts),
        "total_observed_format_token_upper_bound": sum(totals), "min_tokens": min(totals), "max_tokens": max(totals),
        "p50_tokens": totals[(len(totals)-1)//2], "p95_tokens": totals[int((len(totals)-1)*.95)],
        "distribution": dict(histogram), "overcapacity_inputs": [r for r in counts if not r["fits_capacity"]],
        "all_inputs_within_observed_capacity": all(r["fits_capacity"] for r in counts), "per_input": counts,
        "actual_encoding_requests": 0, "network_requests": 0, "truncations": 0,
        "formal_compute_admission": "pending; source/attention/provider attestation still incomplete",
        "claim_boundary": "Exact local tokenizer/observed service format sizing only; no 125-paper vectors produced"}
    return atomic_write_json(output_path, result, reject_symlink=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-path", type=Path, required=True)
    parser.add_argument("--tokenizer-path", type=Path, required=True)
    parser.add_argument("--tokenizer-sha256", required=True)
    parser.add_argument("--observation-path", type=Path, required=True)
    parser.add_argument("--output-path", type=Path, required=True)
    parser.add_argument("--capacity", type=int, default=2048)
    print(size(**vars(parser.parse_args())))
