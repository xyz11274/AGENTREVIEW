"""Offline transport and capacity boundaries; no model or real API requests."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import httpx

from agentreview.research_v2.embedding_single_lane import RemoteSingleLaneEmbedding
from agentreview.research_v2.io import value_sha256
from agentreview.services.embedding import effective_audit, validate_config


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.human = {"model_id": "Qwen/Qwen3-Embedding-8B", "model_revision": "pinned",
                      "max_length": 1843, "lane": "remote:offline-transport-test"}
        self.human["remote_provider_sha256"] = value_sha256({"service_sha256": "fixture"})
        self.identity = {"human_compute_identity": self.human, "service_sha256": "fixture"}
        self.common = {"fingerprint": value_sha256(self.identity), "human_compute_identity": self.human}
        self.service = {"url": "http://127.0.0.1:1", "timeout_seconds": 1,
                        **copy.deepcopy(self.common)}
        self.sent = []
        self.alter = False
        self.fail = False

    def handler(self, request):
        self.sent.append(request.url.path)
        if request.url.path == "/identity":
            return httpx.Response(200, json={**self.common, "identity": self.identity})
        if request.url.path == "/health":
            return httpx.Response(200, json={**self.common, "status": "ready"})
        if self.fail:
            raise httpx.ConnectError("offline test transport outage", request=request)
        common = copy.deepcopy(self.common)
        if self.alter:
            common["human_compute_identity"]["lane"] = "different-lane"
        body = json.loads(request.content)
        self.assertEqual(body["fingerprint"], self.common["fingerprint"])
        if request.url.path == "/audit":
            lengths = list(map(len, body["texts"]))
            return httpx.Response(200, json={**common, "audit": {
                "total_count": len(lengths), "truncated_count": sum(n > 1843 for n in lengths),
                "max_token_count_before_truncation": max(lengths), "max_length": 1843}})
        return httpx.Response(200, json={**common, "vectors": [[1.0] + [0.0] * 4095]})

    def client(self):
        real_client = httpx.Client
        with patch("agentreview.research_v2.embedding_single_lane.httpx.Client",
                   side_effect=lambda **kwargs: real_client(transport=httpx.MockTransport(self.handler), **kwargs)):
            return RemoteSingleLaneEmbedding(service=self.service)

    def test_observed_identity_audit_batching_and_exact_vector(self):
        client = self.client()
        self.addCleanup(client.close)
        self.assertTrue(client.human_runtime_verified)
        audit = client.audit_token_lengths(["exact text"] * 130)
        self.assertEqual(audit["total_count"], 130)
        self.assertEqual(self.sent.count("/audit"), 2)
        self.assertEqual(client.embed(["exact text"])[0][0], 1.0)

    def test_changed_lane_rejected_on_each_response(self):
        client = self.client()
        self.addCleanup(client.close)
        self.alter = True
        with self.assertRaisesRegex(ValueError, "changed.*identity"):
            client.audit_token_lengths(["exact text"])
        with self.assertRaisesRegex(ValueError, "changed.*identity"):
            client.embed(["exact text"])

    def test_transport_failure_propagates_without_retry_or_fallback(self):
        client = self.client()
        self.addCleanup(client.close)
        self.fail = True
        with self.assertRaises(httpx.ConnectError):
            client.embed(["exact text"])
        self.assertEqual(self.sent, ["/identity", "/health", "/encode"])

    def test_provider_fingerprint_must_match_actual_identity(self):
        self.identity["service_sha256"] = "altered"
        with self.assertRaisesRegex(ValueError, "provider fingerprint"):
            self.client()

    def test_human_cache_key_must_bind_full_provider(self):
        self.human["remote_provider_sha256"] = "0" * 64
        self.common["fingerprint"] = value_sha256(self.identity)
        self.service.update(copy.deepcopy(self.common))
        with self.assertRaisesRegex(ValueError, "cache identity"):
            self.client()


class CapacityTests(unittest.TestCase):
    def test_effective_deployment_cap_precedes_original_model_cap(self):
        class Adapter:
            def audit_token_lengths(self, texts):
                return {"max_token_count_before_truncation": max(map(len, texts))}

        result = effective_audit(Adapter(), ["x" * 1843, "x" * 1844], 1843)
        self.assertEqual(result["max_length"], 1843)
        self.assertEqual(result["truncated_count"], 1)
        self.assertEqual(result["max_token_count_before_truncation"], 1844)

    def test_template_cannot_start_and_does_not_load_model(self):
        config = json.loads((Path(__file__).resolve().parents[1] / "configs" / "embedding.example.json").read_text())
        with self.assertRaisesRegex(ValueError, "placeholders"):
            validate_config(config)


if __name__ == "__main__":
    unittest.main()
