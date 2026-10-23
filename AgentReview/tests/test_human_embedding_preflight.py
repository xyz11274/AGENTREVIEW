"""Offline tests only: no model loads or real HTTP/embedding calls."""
from __future__ import annotations

from argparse import Namespace
import json
from pathlib import Path

import pytest

from preflight_human_embedding import (ObservationCache, TwoRequestLedger,
                                      audit_input, run, verify_response)
from agentreview.research_v2.io import file_sha256


class LocalTokenCounter:
    def encode(self, text, add_special_tokens=False):
        assert add_special_tokens is False
        return Namespace(ids=[0] * len(text.split()))


def test_actual_input_capacity_is_checked_with_terminal_upper_bound():
    assert audit_input(LocalTokenCounter(), "one two", 3)["max_actual_tokens"] == 3
    with pytest.raises(ValueError, match="before encoding"):
        audit_input(LocalTokenCounter(), "one two three", 3)
    with pytest.raises(ValueError):
        audit_input(LocalTokenCounter(), " ", 2048)


def test_failed_or_interrupted_requests_are_consumed_without_retry(tmp_path):
    ledger = TwoRequestLedger(tmp_path)
    request = {"input": ["body"]}
    ledger.reserve("document", request, {}, {"test": True})
    with pytest.raises(RuntimeError, match="no retry"):
        TwoRequestLedger(tmp_path).reserve("document", request, {}, {"test": True})
    ledger.reserve("query", request, {}, {"test": True})
    with pytest.raises(RuntimeError, match="consumed"):
        ledger.reserve("query", request, {}, {"test": True})
    assert len(json.loads(ledger.path.read_text())["requests"]) == 2


def test_observation_cache_restores_but_never_crosses_identity(tmp_path):
    request = {"input": ["unmodified body"]}
    identity = {"observed": "test-only", "attention": None}
    response = {"data": [{"embedding": [0.0, 1.0]}]}
    cache = ObservationCache(tmp_path, identity)
    cache.put(request, response)
    assert cache.get(request) == response
    assert ObservationCache(tmp_path, identity).get(request) == response
    with pytest.raises(KeyError):
        ObservationCache(tmp_path, {**identity, "attention": "different"}).get(request)
    with pytest.raises(KeyError):
        cache.get({"input": ["changed body"]})
    path = tmp_path / (cache.key(request) + ".json")
    state = json.loads(path.read_text())
    state["response"]["data"][0]["embedding"] = [1.0, 0.0]
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError):
        ObservationCache(tmp_path, identity).get(request)


@pytest.mark.parametrize("mutation", ["identity", "dimension", "nonfinite", "norm", "usage"])
def test_response_identity_and_vector_faults_are_rejected(mutation):
    health = {"model": "test-model", "model_revision": "test-revision", "deployment_id": "test-deploy", "dimensions": 2}
    response = {**health, "data": [{"index": 0, "embedding": [0.0, 1.0]}], "usage": {"prompt_tokens": 2}}
    if mutation == "identity": response["model_revision"] = "other"
    elif mutation == "dimension": response["data"][0]["embedding"] = [1.0]
    elif mutation == "nonfinite": response["data"][0]["embedding"] = [float("nan"), 1.0]
    elif mutation == "norm": response["data"][0]["embedding"] = [0.0, 0.0]
    elif mutation == "usage": response["usage"]["prompt_tokens"] = 4
    with pytest.raises(ValueError):
        verify_response(response, health, {"raw_tokens": 1, "max_actual_tokens": 2})


def test_entire_preflight_fake_transport_consumes_only_two_encodings(tmp_path, monkeypatch):
    import preflight_human_embedding as module
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace
    model = tmp_path / "model"
    model.mkdir()
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "token": 1}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.save(str(model / "tokenizer.json"))
    health = {"model": "explicit-test-double", "model_revision": "test-only", "deployment_id": "offline-transport",
              "model_path": str(model), "status": "ready", "truncation": False, "dimensions": 2,
              "max_input_tokens": 2048, "config_sha256": {"tokenizer.json": file_sha256(model / "tokenizer.json")}}
    class Response:
        status_code = 200
        def __init__(self, data):
            self.value = data
            self.content = json.dumps(data).encode()
        def json(self): return self.value
        def raise_for_status(self): pass
    class Transport:
        posts = []
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url): return Response(health if url.endswith("/health") else {"data": []})
        def post(self, url, json):
            self.posts.append(json)
            assert len(json["input"]) == 1
            count = len(tokenizer.encode(json["input"][0], add_special_tokens=False).ids) + 1
            return Response({**{k: health[k] for k in ("model", "model_revision", "deployment_id")},
                             "data": [{"index": 0, "embedding": [0.0, 1.0]}], "usage": {"prompt_tokens": count}})
    transport = Transport()
    monkeypatch.setattr(module.httpx, "Client", lambda **kwargs: transport)
    monkeypatch.setattr(module, "select_source", lambda *args: ("explicit offline body", {"source_admitted": False, "test_only": True}))
    output = tmp_path / "output"
    run(Namespace(endpoint="http://127.0.0.1:18100/v1", output=output, cache_root=tmp_path / "cache",
                  raw_train="never-read-test-input", source_list="never-read-test-list"))
    summary = json.loads((output / "summary.json").read_text())
    assert len(transport.posts) == 2
    assert summary["real_encoding_requests_attempted"] == 2
    assert summary["formal_embedding_admission"] == "pending"
    assert all(row["additional_encoding_requests"] == 0 for row in summary["cache_checks"])
    assert summary["overcapacity"]["rejected_before_transport"] is True
    # A repeated invocation may inspect health but can never encode again.
    with pytest.raises(RuntimeError, match="no retry"):
        run(Namespace(endpoint="http://127.0.0.1:18100/v1", output=output, cache_root=tmp_path / "cache",
                      raw_train="never-read-test-input", source_list="never-read-test-list"))
    assert len(transport.posts) == 2
