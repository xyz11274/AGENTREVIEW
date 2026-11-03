"""Pinned single-lane transport for the host-owned human memory runtime."""
from __future__ import annotations

import copy
import math
from urllib.parse import urlparse

import httpx


class RemoteSingleLaneEmbedding:
    """Use one observed remote encoder, without local loading or fallback."""

    def __init__(self, *, service):
        from agentreview.research_v2.io import value_sha256

        self.service = copy.deepcopy(service)
        endpoint = urlparse(service["url"])
        if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
                or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
            raise ValueError("Remote single-lane endpoint requires a credential-free HTTP(S) URL")
        timeout = service["timeout_seconds"]
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Remote encoder timeout must be finite and positive")
        self.fingerprint = service["fingerprint"]
        self.human_compute_identity = copy.deepcopy(service["human_compute_identity"])
        self.model_name = self.human_compute_identity["model_id"]
        self.revision = self.human_compute_identity["model_revision"]
        self.embedding_spec = {"single_lane": True, "dimension": 4096}
        self.human_runtime_verified = False
        self.http = httpx.Client(base_url=service["url"].rstrip("/"), timeout=timeout,
                                 trust_env=False, follow_redirects=False)
        self._stats = {}
        try:
            response = self._request("GET", "/identity")
            response.raise_for_status()
            data = response.json()
            self._verify(data)
            if value_sha256(data["identity"]) != self.fingerprint:
                raise ValueError("Remote encoder provider fingerprint differs")
            if data["identity"].get("human_compute_identity") != self.human_compute_identity:
                raise ValueError("Remote provider does not bind its human computation identity")
            provider = {key: value for key, value in data["identity"].items() if key != "human_compute_identity"}
            if value_sha256(provider) != self.human_compute_identity.get("remote_provider_sha256"):
                raise ValueError("Human vector cache identity does not bind the actual remote provider")
            health_response = self._request("GET", "/health")
            health_response.raise_for_status()
            health = health_response.json()
            self._verify(health)
            if health.get("status") != "ready":
                raise ValueError("Frozen remote encoder is not ready")
            self.human_runtime_verified = True
        except Exception:
            self.http.close()
            raise

    def _verify(self, data):
        if (data.get("fingerprint") != self.fingerprint
                or data.get("human_compute_identity") != self.human_compute_identity):
            raise ValueError("Remote encoder changed its frozen single-lane identity")

    def _request(self, method, route, **kwargs):
        from .runtime_limits import request_deadline, remaining_seconds

        with request_deadline() as deadline:
            remaining = remaining_seconds(deadline)
            timeout = self.service["timeout_seconds"]
            if remaining is not None:
                timeout = min(timeout, remaining)
            response = self.http.request(method, route, timeout=timeout, **kwargs)
            remaining_seconds(deadline)
            return response

    def _post(self, route, texts):
        response = self._request("POST", route, json={"fingerprint": self.fingerprint, "texts": texts})
        response.raise_for_status()
        data = response.json()
        self._verify(data)
        return data

    @property
    def truncation_stats(self):
        return dict(self._stats)

    def audit_token_lengths(self, texts):
        texts = list(texts)
        if any(not isinstance(text, str) for text in texts):
            raise ValueError("Remote embedding requires exact string inputs")
        result = {"total_count": 0, "truncated_count": 0,
                  "max_token_count_before_truncation": 0,
                  "max_length": self.human_compute_identity["max_length"]}
        for offset in range(0, len(texts), 128):
            batch = texts[offset:offset + 128]
            value = self._post("/audit", batch)["audit"]
            if (value.get("total_count") != len(batch)
                    or value.get("max_length") != result["max_length"]
                    or any(type(value.get(k)) is not int or value[k] < 0 for k in
                           ("total_count", "truncated_count", "max_token_count_before_truncation"))):
                raise ValueError("Remote token capacity audit is inconsistent")
            result["total_count"] += value["total_count"]
            result["truncated_count"] += value["truncated_count"]
            result["max_token_count_before_truncation"] = max(
                result["max_token_count_before_truncation"], value["max_token_count_before_truncation"])
        self._stats = result
        return dict(result)

    def embed(self, texts):
        import numpy as np

        result = []
        for text in texts:
            if not isinstance(text, str):
                raise ValueError("Remote embedding requires exact string inputs")
            data = self._post("/encode", [text])
            vectors = data.get("vectors")
            if not isinstance(vectors, list) or len(vectors) != 1:
                raise ValueError("Remote encoder requires exactly one vector per input")
            vector = np.asarray(vectors[0], dtype=np.float32)
            if (vector.shape != (4096,) or not np.isfinite(vector).all()
                    or abs(float(np.linalg.norm(vector)) - 1.0) > 1e-5):
                raise ValueError("Remote encoder returned an invalid normalized FP32 vector")
            result.append(vector.tolist())
        return result

    def __call__(self, texts):
        return self.embed(texts)

    def close(self):
        self.http.close()
