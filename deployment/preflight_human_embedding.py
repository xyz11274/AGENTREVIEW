"""Two-request, observation-only check of an existing local embedding service.

This does not admit the service as a formal HumanEmbedding provider. A service
whose executable source or attention backend cannot be attested stays pending.
The cache namespace is deliberately incompatible with formal human vectors.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

import httpx

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.io import atomic_write_json, file_sha256, value_sha256
from agentreview.research_v2.human_memory_runtime import _HostAuthenticatedStore
from agentreview.research_v2.human_review_source import extract_fields


def audit_input(tokenizer, text, capacity):
    """Conservative raw-token + one terminal-token bound, never truncation."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Preflight input must be nonempty exact text")
    raw = len(tokenizer.encode(text, add_special_tokens=False).ids)
    upper = raw + 1
    if type(capacity) is not int or not 0 < capacity or upper > capacity:
        raise ValueError("Complete input exceeds observed service capacity before encoding")
    return {"raw_tokens": raw, "terminal_token_upper_bound": 1,
            "max_actual_tokens": upper, "max_length": capacity, "truncation": False}


class TwoRequestLedger:
    """Reserve on durable disk before transport; failures and crashes count."""
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "request-ledger.json"

    def reserve(self, purpose, request, audit, observed_identity):
        if purpose not in {"document", "query"} or len(request.get("input", [])) != 1:
            raise ValueError("Exactly one input for one distinct preflight purpose")
        with (self.root / "request-ledger.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = json.loads(self.path.read_text()) if self.path.exists() else {
                "protocol": "human-real-embedding-preflight-budget-v1", "max_requests": 2,
                "requests": [], "retries": 0, "formal_provider_admitted": False}
            if (len(state["requests"]) >= 2
                    or any(r["purpose"] == purpose for r in state["requests"])):
                raise RuntimeError("Embedding request budget consumed; no retry is permitted")
            row = {"ordinal": len(state["requests"]) + 1, "purpose": purpose,
                   "request_sha256": value_sha256(request), "request": request,
                   "input_sha256": hashlib.sha256(request["input"][0].encode()).hexdigest(),
                   "audit": audit, "observed_identity_sha256": value_sha256(observed_identity),
                   "reserved_unix": time.time(), "status": "reserved_counts_as_attempt"}
            state["requests"].append(row)
            atomic_write_json(self.path, state, immutable=False, reject_symlink=True)
            return row


class ObservationCache:
    """Host-authenticated real observation cache; never a formal vector cache."""
    def __init__(self, root, identity):
        self.store = _HostAuthenticatedStore(root)
        self.identity = identity
        self.transport_requests = 0

    def key(self, request):
        return value_sha256({"protocol": "embedding-preflight-observation-cache-v1",
                             "request": request, "observed_identity": self.identity,
                             "formal_eligible": False})

    def put(self, request, response):
        key = self.key(request)
        self.store.write(key, {"protocol": "embedding-preflight-observation-cache-v1",
            "formal_eligible": False, "request_sha256": value_sha256(request),
            "observed_identity": self.identity, "response": response,
            "response_sha256": value_sha256(response)})

    def get(self, request):
        row = self.store.read(self.key(request))
        if row is None:
            raise KeyError("Preflight cache miss; reading never sends a request")
        if (row.get("formal_eligible") is not False
                or row.get("observed_identity") != self.identity
                or row.get("request_sha256") != value_sha256(request)
                or row.get("response_sha256") != value_sha256(row.get("response"))):
            raise ValueError("Preflight cache observation identity changed")
        return row["response"]


def verify_response(response, health, audit):
    if (response.get("model") != health["model"]
            or response.get("model_revision") != health["model_revision"]
            or response.get("deployment_id") != health["deployment_id"]):
        raise ValueError("Embedding response changed deployment identity")
    data = response.get("data")
    if not isinstance(data, list) or len(data) != 1 or data[0].get("index") != 0:
        raise ValueError("Embedding must return exactly one input vector")
    vector = data[0].get("embedding")
    if (not isinstance(vector, list) or len(vector) != health["dimensions"]
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)):
        raise ValueError("Embedding returned wrong dimensions or nonfinite values")
    norm = math.sqrt(sum(v*v for v in vector))
    if not math.isfinite(norm) or abs(norm - 1) > 1e-4:
        raise ValueError("Embedding L2 normalization is inconsistent")
    usage = response.get("usage", {})
    if usage.get("prompt_tokens") not in {audit["raw_tokens"], audit["max_actual_tokens"]}:
        raise ValueError("Observed embedding usage disagrees with bounded exact tokenizer count")
    return {"dimension": len(vector), "finite": True, "l2_norm": norm,
            "vector_sha256": value_sha256(vector), "usage": usage,
            "embedding_finish_reason": None,
            "finish_reason_note": "Embedding endpoint has no generation finish_reason."}


def select_source(raw_path, provisional_path):
    provisional = json.loads(Path(provisional_path).read_text())
    selected = provisional["cohorts"]["offline_acceptance_40"][0]
    with Path(raw_path).open() as stream:
        for line, raw in enumerate(stream, 1):
            if line != selected["line"]:
                continue
            paper = json.loads(raw)
            if (paper["id"] != selected["paper_id"]
                    or value_sha256(paper) != selected["observed_features"]["record_sha256"]):
                raise ValueError("Selected raw record differs from previously byte-checked source")
            for thread_index, thread in enumerate(paper["reviews"]):
                for message_index, message in enumerate(thread):
                    try:
                        fields = extract_fields(message)
                    except ValueError:
                        continue
                    field, full = next(iter(fields.items()))
                    # This is an exact raw prefix, not a rewritten review.
                    text = full[:1024]
                    return text, {"paper_id": paper["id"], "line": line,
                        "thread": thread_index, "message": message_index, "field": field,
                        "start": 0, "end": len(text), "field_sha256": hashlib.sha256(full.encode()).hexdigest(),
                        "original_record_sha256": value_sha256(paper),
                        "source_admitted": False, "formal_corpus": False,
                        "purpose": "one authorized real encoder preflight, never corpus admission",
                        "source_list_path": str(Path(provisional_path).resolve()),
                        "source_list_sha256": file_sha256(provisional_path)}
    raise ValueError("Selected raw train record not found")


def run(args):
    endpoint = args.endpoint.rstrip("/")
    url = urlsplit(endpoint)
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"} or url.username or url.password:
        raise ValueError("Preflight is restricted to existing credential-free loopback service")
    root = Path(args.output).resolve()
    root.mkdir(parents=True, exist_ok=True)
    ledger = TwoRequestLedger(root)
    with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as http:
        health_response = http.get(endpoint.removesuffix("/v1") + "/health")
        health_response.raise_for_status()
        health = health_response.json()
        atomic_write_json(root / "health-before.json", health, reject_symlink=True)
        models = http.get(endpoint + "/models")
        models.raise_for_status()
        atomic_write_json(root / "models.json", models.json(), reject_symlink=True)
        if health.get("status") != "ready" or health.get("truncation") is not False:
            raise ValueError("Service must attest ready status and no truncation")
        model_path = Path(health["model_path"])
        for filename, digest in health["config_sha256"].items():
            if Path(filename).name != filename or file_sha256(model_path / filename) != digest:
                raise ValueError("Local model/tokenizer configuration differs from service receipt")
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_file(str(model_path / "tokenizer.json"))
        document, source = select_source(args.raw_train, args.source_list)
        atomic_write_json(root / "document-source.json", source, reject_symlink=True)
        query = ("Instruct: Retrieve human peer-review passages suggesting methodological checks.\n"
                 "Query: Check whether missing-modality inference and encoder scaling claims have evidence.")
        # Do not pretend this observed service identity is the complete formal
        # compute identity. Current source/attention attestation is unavailable.
        observed = {"health": health, "config_hashes_verified_from_local_files": True,
            "input_format": "exact UTF-8; document original prefix; query explicit Instruct/Query",
            "attention": None, "executable_source_available": False,
            "formal_provider_admitted": False,
            "formal_blockers": ["Current executable source is absent; historical pyc is an older terminal-token implementation.",
                                "Live service does not expose independently verifiable attention/backend identity.",
                                "Existing formal remote provider is FP32 multi-lane; this FP16 service is not that provider."]}
        atomic_write_json(root / "observed-identity.json", observed, reject_symlink=True)
        cache = ObservationCache(args.cache_root, observed)
        checks = []
        requests = []
        for purpose, text in (("document", document), ("query", query)):
            audit = audit_input(tokenizer, text, health["max_input_tokens"])
            request = {"model": health["model"], "input": [text], "dimensions": health["dimensions"], "encoding_format": "float"}
            requests.append(request)
            row = ledger.reserve(purpose, request, audit, observed)
            atomic_write_json(root / f"{purpose}-request-before-transport.json", row, reject_symlink=True)
            start = time.monotonic()
            try:
                response = http.post(endpoint + "/embeddings", json=request)
                raw_response = response.content
                # Original byte response is immutable and not regenerated by JSON dumping.
                raw_path = root / f"{purpose}-response.raw.json"
                with raw_path.open("xb") as handle:
                    handle.write(raw_response); handle.flush(); os.fsync(handle.fileno())
                response.raise_for_status()
                parsed = response.json()
                check = verify_response(parsed, health, audit)
                cache.put(request, parsed)
                checks.append({"purpose": purpose, "status": "observed_pass", "http_status": response.status_code,
                    "seconds": time.monotonic() - start, "response_raw_sha256": file_sha256(raw_path), **check})
            except Exception as exc:
                checks.append({"purpose": purpose, "status": "failed_no_retry", "error_type": type(exc).__name__,
                               "error": str(exc), "seconds": time.monotonic() - start})
            atomic_write_json(root / f"{purpose}-result.json", checks[-1], reject_symlink=True)
        after = http.get(endpoint.removesuffix("/v1") + "/health")
        after.raise_for_status()
        after = after.json()
        atomic_write_json(root / "health-after.json", after, reject_symlink=True)
        stable = health == after
        if not stable:
            raise ValueError("Deployment identity changed during preflight")
        cache_checks = []
        for request, check in zip(requests, checks):
            if check["status"] != "observed_pass":
                continue
            warm = cache.get(request)
            restored = ObservationCache(args.cache_root, observed).get(request)
            cache_checks.append({"purpose": check["purpose"], "warm_equals_original": value_sha256(warm["data"][0]["embedding"]) == check["vector_sha256"],
                "restore_equals_warm": restored == warm, "additional_encoding_requests": 0,
                "formal_cache_eligible": False})
        try:
            audit_input(tokenizer, "token " * (health["max_input_tokens"] + 1), health["max_input_tokens"])
        except ValueError as exc:
            overcapacity = {"rejected_before_transport": True, "additional_encoding_requests": 0, "error": str(exc)}
        else:
            raise AssertionError("Overcapacity input was accepted")
        summary = {"protocol": "human-real-embedding-preflight-observations-v1", "real_encoding_requests_attempted": len(requests),
            "real_encoding_successes": sum(c["status"] == "observed_pass" for c in checks), "requests_per_input": 1,
            "retry_requests": 0, "formal_embedding_admission": "pending", "corpus_encoding_performed": False,
            "observed_checks": checks, "deployment_stable": stable, "cache_checks": cache_checks,
            "cache_root": str(Path(args.cache_root).resolve()), "overcapacity": overcapacity,
            "total_actual_prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in checks),
            "paid_api_fee": "unknown", "local_device_time_cost": "unknown", "formal_blockers": observed["formal_blockers"]}
        atomic_write_json(root / "summary.json", summary, reject_symlink=True)
        print(json.dumps({k: v for k, v in summary.items() if k not in {"observed_checks", "cache_checks"}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:18100/v1")
    parser.add_argument("--output", required=True)
    parser.add_argument("--cache-root", required=True)
    parser.add_argument("--raw-train", required=True)
    parser.add_argument("--source-list", required=True)
    run(parser.parse_args())
