"""Bounded public Semantic Scholar preparation, without API credentials/models.

At most one GET per missing target, at most15 requests, no retries. A rate-limit
or service/auth failure stops the batch and preserves all unattempted targets.
Raw response bytes and exact request identities are retained for later review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.io import _output_target, atomic_write_json, file_sha256, read_json, safe_component


def fetch(*, preparation_receipt, output_root):
    import requests
    # Preserve lexical parents for the common no-symlink artifact check.
    root = Path(os.path.abspath(Path(output_root).expanduser()))
    if root.exists(): raise ValueError("Use a new response-capture directory")
    receipt = read_json(preparation_receipt)
    targets = [row for split in ("static", "rotating")
               for row in receipt["partitions"][split].get("missing", [])]
    if len(targets) > 15 or len({row["paper_id"] for row in targets}) != len(targets):
        raise ValueError("Public S2 preparation is bounded to15 unique missing targets")
    for target in targets:
        safe_component(target["paper_id"], name="public S2 target paper_id")
        if not isinstance(target.get("title"), str) or not target["title"].strip():
            raise ValueError("Public S2 target requires its exact nonempty frozen query title")
    _output_target(root / "request-policy.json", reject_symlink=True)
    policy = {"protocol": "human-preflight-public-s2-request-policy-v1", "targets": targets,
              "max_requests": 15, "max_requests_per_target": 1, "automatic_retries": 0,
              "timeout_seconds": 20, "minimum_interval_seconds": 1.2,
              "api_key_used": False, "generative_calls": 0, "embedding_calls": 0,
              "stop_on_status": [401, 403, 408, 425, 429, 500, 502, 503, 504],
              "source_receipt": {"path": str(Path(preparation_receipt).resolve()), "sha256": file_sha256(preparation_receipt)}}
    atomic_write_json(root / "request-policy.json", policy, reject_symlink=True)
    class NoAuth(requests.auth.AuthBase):
        def __call__(self, request): return request
    session = requests.Session()
    session.auth = NoAuth()  # Explicitly suppress .netrc credential injection.
    session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
    results, last_started, stopped = [], None, None
    for target in targets:
        if stopped is not None:
            results.append({"paper_id": target["paper_id"], "status": "not_attempted_batch_stopped", "reason": stopped})
            continue
        if last_started is not None:
            remaining = 1.2 - (time.monotonic() - last_started)
            if remaining > 0: time.sleep(remaining)
        params = {"query": target["title"], "limit": 50,
                  "fields": "paperId,externalIds,title,abstract,year,publicationDate,venue,authors,url"}
        request = {"paper_id": target["paper_id"], "endpoint": "https://api.semanticscholar.org/graph/v1/paper/search",
                   "method": "GET", "params": params, "auth": "none", "timeout": 20, "attempt": 1}
        request_path = root / "requests" / (target["paper_id"] + ".json")
        atomic_write_json(request_path, request, reject_symlink=True)
        last_started = time.monotonic()
        try:
            response = session.get(request["endpoint"], params=params, timeout=20,
                                   headers={"Accept": "application/json"}, allow_redirects=False)
            raw_path = root / "responses" / (target["paper_id"] + ".body")
            _output_target(raw_path, reject_symlink=True)
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(raw_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                output.write(response.content)
                output.flush()
                os.fsync(output.fileno())
            result = {"paper_id": target["paper_id"], "status": "http_response", "http_status": response.status_code,
                      "request": {"path": str(request_path), "sha256": file_sha256(request_path)},
                      "raw_response": {"path": str(raw_path), "sha256": hashlib.sha256(response.content).hexdigest()},
                      "response_bytes": len(response.content), "elapsed_seconds": time.monotonic() - last_started,
                      "headers": {key: value for key, value in response.headers.items()
                                  if key.casefold() in {"content-type", "date", "retry-after", "x-request-id"}}}
            if response.status_code != 200:
                stopped = "public_s2_http_" + str(response.status_code)
            else:
                try:
                    document = response.json()
                    if not isinstance(document, dict) or not isinstance(document.get("data", []), list):
                        raise ValueError("Invalid public S2 metadata shape")
                    atomic_write_json(root / "responses" / (target["paper_id"] + ".json"), document, reject_symlink=True)
                except (ValueError, requests.JSONDecodeError):
                    stopped = "invalid_public_s2_metadata_response"
        except requests.RequestException as exc:
            # Diagnostic class only; proxy credential values must not enter logs.
            result = {"paper_id": target["paper_id"], "status": "transport_failure",
                      "exception_type": type(exc).__name__, "elapsed_seconds": time.monotonic() - last_started,
                      "request": {"path": str(request_path), "sha256": file_sha256(request_path)}}
            stopped = "public_s2_transport_failure"
        results.append(result)
        atomic_write_json(root / "progress.json", {"policy": str(root / "request-policy.json"), "records": results}, immutable=False, reject_symlink=True)
    return atomic_write_json(root / "receipt.json", {"protocol": "human-preflight-public-s2-capture-v1",
        "status": "captured_pending_metadata_admission" if stopped is None else "pending_public_metadata_access",
        "request_count": sum(row["status"] in {"http_response", "transport_failure"} for row in results),
        "records": results, "stop_reason": stopped, "model_calls": {"generative": 0, "embedding": 0},
        "api_key_used": False, "formal_s2_ready": False}, reject_symlink=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preparation-receipt", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    print(fetch(**vars(parser.parse_args())))
