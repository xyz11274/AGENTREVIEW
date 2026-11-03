"""Offline transport contracts; no real model, tokenizer, network or GPU is used."""
from __future__ import annotations

import builtins
import copy
import json

import httpx
import pytest

from agentreview.research_v2.human_memory_runtime import (
    ImmutableHumanVectors,
    VerifiedHumanEmbeddingAdapter,
)
from agentreview.research_v2.io import value_sha256
from agentreview.research_v2 import embedding_single_lane as embedding_client
from agentreview.research_v2.embedding_single_lane import RemoteSingleLaneEmbedding


def unit_vector():
    return [1.0] + [0.0] * 4095


@pytest.fixture
def provider(monkeypatch):
    """A deliberately fake provider observes exact requests without encoding."""
    provider_identity = {
        "protocol": "TEST_ONLY_OFFLINE_PROVIDER_IDENTITY",
        "service_sha256": "b" * 64,
    }
    compute = {
        "model_id": "Qwen/Qwen3-Embedding-8B",
        "model_revision": "1" * 40,
        "tokenizer_sha256": "a" * 64,
        "input_format": "TEST_ONLY_OFFLINE_FORMAT",
        "pooling": "last_token",
        "normalize": True,
        "dtype": "float32",
        "lane": "remote:TEST_ONLY_OFFLINE_PROVIDER",
        "runtime": {"torch": "TEST_ONLY_NOT_OBSERVED"},
        "attention": "sdpa",
        "batch_size": 1,
        "max_length": 64,
        "input_contract": "complete-input-no-truncation-v2",
        "dimension": 4096,
        "remote_provider_sha256": value_sha256(provider_identity),
    }
    identity = {
        **provider_identity,
        "human_compute_identity": copy.deepcopy(compute),
    }
    state = {
        "fingerprint": value_sha256(identity),
        "compute": copy.deepcopy(compute),
        "identity": identity,
        "vector": unit_vector(),
        "requests": [],
        "audit_override": {},
        "status": {},
    }
    service = {
        "url": "http://offline-encoder.invalid",
        "timeout_seconds": 2,
        "fingerprint": state["fingerprint"],
        "human_compute_identity": copy.deepcopy(compute),
    }

    def handle(request):
        payload = json.loads(request.content) if request.content else None
        state["requests"].append((request.method, request.url.path, payload))
        status = state["status"].get(request.url.path, 200)
        if status != 200:
            return httpx.Response(status, json={"error": "TEST_ONLY_PROVIDER_UNAVAILABLE"})
        data = {
            "fingerprint": state["fingerprint"],
            "human_compute_identity": copy.deepcopy(state["compute"]),
        }
        if request.url.path == "/identity":
            data["identity"] = copy.deepcopy(state["identity"])
        elif request.url.path == "/health":
            data["status"] = "ready"
        else:
            assert payload["fingerprint"] == service["fingerprint"]
            texts = payload["texts"]
            # Character counts are synthetic test fixtures, never token evidence.
            data["audit"] = {
                "total_count": len(texts),
                "truncated_count": sum(len(text) > 64 for text in texts),
                "max_token_count_before_truncation": max(map(len, texts)),
                "max_length": 64,
                **state["audit_override"],
            }
            if request.url.path == "/encode":
                assert len(texts) == 1
                data["vectors"] = [copy.deepcopy(state["vector"])]
        # Include non-finite provider output in negative tests deliberately.
        return httpx.Response(200, content=json.dumps(data).encode(),
                              headers={"content-type": "application/json"})

    real_client = httpx.Client

    def client_factory(**kwargs):
        return real_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(embedding_client.httpx, "Client", client_factory)
    return service, state


def test_complete_unicode_and_whitespace_inputs_survive_verified_adapter(provider, monkeypatch):
    service, state = provider
    real_import = builtins.__import__
    forbidden = ("torch", "transformers", "sentence_transformers", "huggingface_hub",
                 "memory_evolution.embedding_adapter")

    def guarded_import(name, *args, **kwargs):
        if any(name == module or name.startswith(module + ".") for module in forbidden):
            pytest.fail("The remote-only client must not import a local model or tokenizer")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    text = "  人工评审\r\n\nQuality:\t exact text\x00\n "
    remote = RemoteSingleLaneEmbedding(service=service)
    try:
        verified = VerifiedHumanEmbeddingAdapter(remote, service["human_compute_identity"])
        vectors = ImmutableHumanVectors(verified, {
            "compute_identity": service["human_compute_identity"],
        })
        first = vectors.encode(text)
        assert vectors.encode(text) == first == unit_vector()
        assert remote.human_runtime_verified and verified.human_runtime_verified
        assert vectors.stats["encoded_texts"] == 1
        assert vectors.stats["cache_hits"] == 1
        encode_payloads = [body for _, path, body in state["requests"] if path == "/encode"]
        assert encode_payloads == [{"fingerprint": service["fingerprint"], "texts": [text]}]
        assert all(body["texts"] == [text] for _, path, body in state["requests"] if path == "/audit")
    finally:
        remote.close()


def test_changed_full_provider_identity_is_rejected_before_use(provider):
    service, state = provider
    state["identity"]["service_sha256"] = "c" * 64
    with pytest.raises(ValueError, match="fingerprint differs"):
        RemoteSingleLaneEmbedding(service=service)
    assert [path for _, path, _ in state["requests"]] == ["/identity"]


def test_provider_fingerprint_must_bind_the_expected_human_identity(provider):
    service, state = provider
    state["identity"]["human_compute_identity"]["pooling"] = "changed"
    service["fingerprint"] = state["fingerprint"] = value_sha256(state["identity"])
    with pytest.raises(ValueError, match="does not bind its human computation identity"):
        RemoteSingleLaneEmbedding(service=service)


def test_changed_provider_cannot_reuse_existing_human_vector_cache(provider, tmp_path):
    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    cache_root = tmp_path / "vectors"
    try:
        verified = VerifiedHumanEmbeddingAdapter(remote, service["human_compute_identity"])
        vectors = ImmutableHumanVectors(verified, {
            "compute_identity": service["human_compute_identity"],
        }, cache_root)
        assert vectors.encode("exact cached source") == unit_vector()
        assert len(list(cache_root.glob("*.json"))) == 1
    finally:
        remote.close()

    # A restarted provider has a different service binary but repeats the old
    # human identity. Rehashing its outer envelope must not authorize old cache.
    state["identity"]["service_sha256"] = "c" * 64
    service["fingerprint"] = state["fingerprint"] = value_sha256(state["identity"])
    with pytest.raises(ValueError, match="cache identity does not bind the actual remote provider"):
        RemoteSingleLaneEmbedding(service=service)
    assert len([path for _, path, _ in state["requests"] if path == "/encode"]) == 1
    assert state["requests"][-1][1] == "/identity"


@pytest.mark.parametrize("route", ["/audit", "/encode"])
@pytest.mark.parametrize("change", ["fingerprint", "dtype", "tokenizer_sha256"])
def test_live_provider_identity_drift_cannot_be_accepted(provider, route, change):
    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    try:
        if change == "fingerprint":
            state["fingerprint"] = "changed"
        else:
            state["compute"][change] = "changed"
        with pytest.raises(ValueError, match="changed its frozen single-lane identity"):
            if route == "/audit":
                remote.audit_token_lengths(["exact"])
            else:
                remote.embed(["exact"])
    finally:
        remote.close()


def test_audit_batches_preserve_every_input(provider):
    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    texts = [f"exact-{i}  \n" for i in range(257)]
    try:
        audit = remote.audit_token_lengths(texts)
        batches = [body["texts"] for _, path, body in state["requests"] if path == "/audit"]
        assert list(map(len, batches)) == [128, 128, 1]
        assert [text for batch in batches for text in batch] == texts
        assert audit["total_count"] == 257
        assert audit["truncated_count"] == 0
        assert audit["max_token_count_before_truncation"] == max(map(len, texts))
        assert remote.truncation_stats == audit
    finally:
        remote.close()


@pytest.mark.parametrize("override", [
    {"total_count": 2},
    {"total_count": True},
    {"truncated_count": -1},
    {"max_token_count_before_truncation": 1.5},
    {"max_length": 63},
])
def test_inconsistent_capacity_audit_fails_closed(provider, override):
    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    state["audit_override"] = override
    try:
        with pytest.raises(ValueError, match="capacity audit is inconsistent"):
            remote.audit_token_lengths(["exact input"])
        assert not any(path == "/encode" for _, path, _ in state["requests"])
    finally:
        remote.close()


@pytest.mark.parametrize("override", [
    {"max_token_count_before_truncation": 65, "truncated_count": 0},
    {"max_token_count_before_truncation": 63, "truncated_count": 1},
])
def test_outer_human_cache_rejects_overcapacity_before_encoding(provider, override):
    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    state["audit_override"] = override
    try:
        verified = VerifiedHumanEmbeddingAdapter(remote, service["human_compute_identity"])
        vectors = ImmutableHumanVectors(verified, {
            "compute_identity": service["human_compute_identity"],
        })
        with pytest.raises(ValueError, match="exceeds audited token capacity"):
            vectors.encode("unaltered complete input")
        assert not any(path == "/encode" for _, path, _ in state["requests"])
    finally:
        remote.close()


def test_service_audit_declares_deployment_capacity_without_truncating_source():
    from remote_1030.embedding_service import effective_audit

    class OriginalModelAudit:
        def __init__(self):
            self.calls = []

        def audit_token_lengths(self, texts):
            self.calls.append(list(texts))
            # Original model accepts both inputs; the allocated lane does not.
            return {"max_token_count_before_truncation": {"短原文 ": 20, "长原文\n": 70}[texts[0]],
                    "max_length": 32768, "truncated_count": 0, "total_count": 1}

    original = OriginalModelAudit()
    assert effective_audit(original, ["短原文 ", "长原文\n"], 64) == {
        "total_count": 2, "truncated_count": 1,
        "max_token_count_before_truncation": 70, "max_length": 64,
    }
    assert original.calls == [["短原文 "], ["长原文\n"]]


@pytest.mark.parametrize("kind", ["short", "long", "zero", "unnormalized", "nan", "infinity"])
def test_invalid_provider_vectors_are_rejected(provider, kind):
    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    vector = unit_vector()
    if kind == "short":
        vector.pop()
    elif kind == "long":
        vector.append(0.0)
    elif kind == "zero":
        vector[0] = 0.0
    elif kind == "unnormalized":
        vector[0] = 2.0
    elif kind == "nan":
        vector[0] = float("nan")
    else:
        vector[0] = float("inf")
    state["vector"] = vector
    try:
        with pytest.raises(ValueError, match="invalid normalized FP32 vector"):
            remote.embed(["exact"])
    finally:
        remote.close()


def test_outage_propagates_after_one_remote_request_without_fallback(provider):
    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    state["status"]["/encode"] = 503
    try:
        with pytest.raises(httpx.HTTPStatusError, match="503"):
            remote.embed(["exact"])
        assert [path for _, path, _ in state["requests"]] == ["/identity", "/health", "/encode"]
    finally:
        remote.close()


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), True])
def test_invalid_timeout_is_rejected_before_connecting(provider, timeout):
    service, state = provider
    service["timeout_seconds"] = timeout
    with pytest.raises(ValueError, match="timeout must be finite and positive"):
        RemoteSingleLaneEmbedding(service=service)
    assert not state["requests"]


@pytest.mark.parametrize("url", [
    "file:///tmp/encoder",
    "http://user:secret@encoder.invalid",
    "http://encoder.invalid?key=secret",
    "http://encoder.invalid#fragment",
])
def test_credential_or_non_http_endpoint_is_rejected_before_connecting(provider, url):
    service, state = provider
    service["url"] = url
    with pytest.raises(ValueError, match="credential-free HTTP"):
        RemoteSingleLaneEmbedding(service=service)
    assert not state["requests"]


def test_expired_study_deadline_rejects_embedding_before_dispatch(provider, tmp_path, monkeypatch):
    from agentreview.research_v2.runtime_limits import RequestWallTimeout

    service, state = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    budget = tmp_path / "expired-budget.json"
    budget.write_text(json.dumps({"deadline_at": 0}))
    monkeypatch.setenv("AGENTREVIEW_CALL_BUDGET", str(budget))
    before = len(state["requests"])
    try:
        with pytest.raises(RequestWallTimeout):
            remote.audit_token_lengths(["exact"])
        with pytest.raises(RequestWallTimeout):
            remote.embed(["exact"])
        assert len(state["requests"]) == before
    finally:
        remote.close()


def test_embedding_timeout_is_limited_by_remaining_request_budget(provider, monkeypatch):
    service, _ = provider
    remote = RemoteSingleLaneEmbedding(service=service)
    request = remote.http.request
    timeouts = []

    def capture(*args, **kwargs):
        timeouts.append(kwargs["timeout"])
        return request(*args, **kwargs)

    monkeypatch.setattr(remote.http, "request", capture)
    monkeypatch.setenv("AGENTREVIEW_REQUEST_WALL_SECONDS", "0.5")
    try:
        remote.audit_token_lengths(["exact"])
        remote.embed(["exact"])
        assert len(timeouts) == 2
        assert all(0 < timeout <= 0.5 for timeout in timeouts)
    finally:
        remote.close()
