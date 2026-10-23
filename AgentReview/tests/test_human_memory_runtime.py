"""Offline contract tests; fake encoders are explicitly marked and never network."""
import copy
import math

import pytest

from agentreview.research_v2.human_memory_runtime import (
    HumanMemoryReader, ImmutableHumanVectors, VerifiedHumanEmbeddingAdapter,
    materialize_human_snapshot, restore_human_snapshot,
)
from agentreview.research_v2.human_review_source import source_from_record, make_corpus
from agentreview.research_v2.io import read_json, value_sha256, atomic_write_json


class FakeTokenizer:
    identity = {"provider": "explicit-offline-codepoint-tokenizer-v1"}

    def __call__(self, text):
        return len(text)


class FakeEmbedding:
    def __init__(self, *, capacity=32768, dimension=4):
        self.human_compute_identity = {
            "model_id": "explicit-offline-fake", "model_revision": "fixture-v1",
            "tokenizer_sha256": "f"*64, "input_format": "exact-utf8",
            "pooling": "fixture", "normalize": True, "dtype": "float64",
            "lane": "cpu-offline-fixture", "runtime": {"fixture": "v1"},
            "offline_fixture": True,
        }
        self.capacity, self.dimension, self.calls, self.audits = capacity, dimension, [], []

    def audit_token_lengths(self, texts):
        self.audits.extend(texts)
        # Deliberately not a character-count approximation: each codepoint
        # occupies two embedding tokens in this explicit fake model.
        n = max((2*len(t) for t in texts), default=0)
        return {"max_token_count_before_truncation": n, "max_length": self.capacity,
                "truncated_count": int(n > self.capacity)}

    def embed(self, texts):
        self.calls.extend(texts)
        return [[1.0] + [0.0]*(self.dimension-1) for _ in texts]


def fixture_corpus(text="before\nQuality: verify the experiment.\nafter"):
    record = {"id": "source-paper", "conference": "ICLR 2024", "reviews": [[
        ["Reviewer", {"scores": {"rating": "5"}, "value": {"review": text}}]
    ]]}
    family = {"protocol": "human-family-admission-v1", "status": "offline_fixture",
              "test_only": True, "paper_id": record["id"], "family_id": "fixture-family",
              "evaluation_identity_sha256": "e"*64, "unresolved": [], "conflicts": []}
    source = source_from_record(record, provenance={"path": "/offline/train.jsonl", "sha256": "a"*64, "line": 1},
        thread=0, message=0, family_receipt=family, allow_offline_fixture=True)
    admission = {"protocol": "human-corpus-admission-v1", "status": "offline_fixture",
                 "test_only": True, "evaluation_identity_sha256": "e"*64,
                 "source_ids_sha256": value_sha256([source["source_id"]]), "unresolved": [], "conflicts": []}
    return make_corpus([source], admission_receipt=admission, status="offline_fixture", allow_offline_fixture=True)


def item(corpus, start=0, end=None, roles=None):
    source = corpus["sources"][0]
    text = source["fields"]["value.review"]
    end = len(text) if end is None else end
    import hashlib
    return {"source_id": source["source_id"], "paper_id": source["paper_id"],
            "field": "value.review", "start": start, "end": end,
            "target_roles": roles or ["QUAL"], "group": "paragraph", "order": 0,
            "text": text[start:end], "text_sha256": hashlib.sha256(text[start:end].encode()).hexdigest(),
            "item_id": "core-item-id"}


def build(corpus, items=None, embedding=None, **kwargs):
    embedding = embedding or FakeEmbedding()
    snapshot = materialize_human_snapshot(corpus=corpus, items=items if items is not None else [item(corpus)],
        program_identity={"program_sha256": "p"*64}, embedding_client=embedding,
        embedding_identity={"compute_identity": embedding.human_compute_identity},
        token_counter=FakeTokenizer(), tokenizer_identity=FakeTokenizer.identity,
        allow_offline_fixture=True, **kwargs)
    return snapshot, embedding


def reader(snapshot, corpus, embedding, role="QUAL", **kwargs):
    return HumanMemoryReader(snapshot=snapshot, corpus=corpus, role=role, current_paper_id="new-paper",
        embedding_client=embedding, embedding_identity={"compute_identity": embedding.human_compute_identity},
        token_counter=FakeTokenizer(), allow_offline_fixture=True, **kwargs)


def test_exact_original_materialization_and_role_empty_fallback():
    corpus = fixture_corpus("  原文\n\nDo not rewrite. \t")
    snapshot, embedding = build(corpus)
    assert snapshot["items"][0]["text"] == corpus["sources"][0]["fields"]["value.review"]
    assert set(snapshot["roles"]) == {"QUAL", "CLAR", "SIGN", "ORIG", "POL"}
    before = len(embedding.calls)
    result = reader(snapshot, corpus, embedding, role="POL").read("new paper")
    assert result["text"] == "" and result["provenance"]["empty_reason"] == "index_empty"
    assert len(embedding.calls) == before
    assert reader(snapshot, corpus, embedding).read("experiment")["text"]


def test_host_rejects_rewritten_text_and_globally_empty_candidate():
    corpus = fixture_corpus()
    bad = item(corpus); bad["text"] = "AI paraphrase"
    with pytest.raises(ValueError, match="exact"):
        build(corpus, [bad])
    with pytest.raises(ValueError, match="All five"):
        build(corpus, [])
    hidden = item(corpus); hidden["candidate_generated_summary"] = "Hidden rewritten text"
    with pytest.raises(ValueError, match="hidden candidate state"):
        build(corpus, [hidden])


def test_snapshot_replay_checks_all_frozen_identity_and_corruption():
    corpus = fixture_corpus()
    snapshot, _ = build(corpus)
    assert restore_human_snapshot(snapshot, corpus=corpus, allow_offline_fixture=True) == snapshot
    with pytest.raises(ValueError, match="frozen binding"):
        restore_human_snapshot(snapshot, corpus=corpus, expected_identity={"program_identity": {"other": True}}, allow_offline_fixture=True)
    altered = copy.deepcopy(snapshot); altered["items"][0]["vector"][0] = 0.5
    with pytest.raises(ValueError, match="identity or bytes"):
        restore_human_snapshot(altered, corpus=corpus, allow_offline_fixture=True)
    with pytest.raises(ValueError):
        restore_human_snapshot(snapshot, corpus=corpus)


def test_query_and_handles_are_scoped_to_single_host_invocation():
    corpus = fixture_corpus()
    snapshot, embedding = build(corpus)
    a = reader(snapshot, corpus, embedding, session_id="same-visible-session")
    b = reader(snapshot, corpus, embedding, session_id="same-visible-session")
    hit = a.query("x")[0]
    with pytest.raises(ValueError, match="only one"):
        a.query("again")
    with pytest.raises(ValueError, match="cross-scope"):
        b.expand_hit(hit["handle"])
    entry = a.expand_hit(hit["handle"])
    with pytest.raises(ValueError, match="cross-scope"):
        a.expand_hit(entry["handle"])
    with pytest.raises(ValueError, match="top_k"):
        reader(snapshot, corpus, embedding).query("x", top_k=21)


def test_adjacency_is_anchored_bounded_once_and_merged():
    corpus = fixture_corpus("a"*300 + "ANCHOR" + "b"*300)
    snapshot, embedding = build(corpus, [item(corpus, 300, 306), item(corpus, 304, 310)])
    result = reader(snapshot, corpus, embedding).read("query")
    assert result["provenance"]["adjacent_tokens"] <= 512
    assert len(result["fragments"]) == 1  # overlapping expanded source is never duplicated
    f = result["fragments"][0]
    original = corpus["sources"][0]["fields"]["value.review"]
    assert f["text"] == original[f["start"]:f["end"]]
    for hit in result["provenance"]["hits"]:
        # Every original expansion is bounded; merged overlapping anchors can
        # create a larger union without recursively expanding the union itself.
        assert 300 <= hit["start"] <= 304
    assert len(result["text"]) <= 2048


def test_actual_embedding_token_capacity_is_not_character_limit():
    corpus = fixture_corpus("字"*1024)
    embedding = FakeEmbedding(capacity=1500)
    with pytest.raises(ValueError, match="actual embedding input"):
        build(corpus, embedding=embedding)
    assert embedding.calls == []


def test_vector_cache_reuses_exact_bytes_but_rebuilds_candidate_identity(tmp_path):
    corpus = fixture_corpus()
    first, embedding = build(corpus, vector_cache_root=tmp_path)
    calls = len(embedding.calls)
    second = materialize_human_snapshot(corpus=corpus, items=[item(corpus)],
        program_identity={"program_sha256": "new-program"}, embedding_client=embedding,
        embedding_identity={"compute_identity": embedding.human_compute_identity},
        token_counter=FakeTokenizer(), tokenizer_identity=FakeTokenizer.identity,
        vector_cache_root=tmp_path, allow_offline_fixture=True)
    assert len(embedding.calls) == calls
    assert first["snapshot_id"] != second["snapshot_id"]
    assert first["items"][0]["vector"] == second["items"][0]["vector"]
    cache_file = next(tmp_path.glob("*.json"))
    bad = read_json(cache_file); bad["vector"][0] = 0.8
    atomic_write_json(cache_file, bad, immutable=False)
    with pytest.raises(ValueError, match="cache identity or bytes"):
        build(corpus, embedding=embedding, vector_cache_root=tmp_path)


def test_compute_identity_change_never_silently_reuses_vectors(tmp_path):
    a = FakeEmbedding(); cache = ImmutableHumanVectors(a, {"compute_identity": a.human_compute_identity}, tmp_path)
    cache.encode("same")
    a.human_compute_identity["dtype"] = "changed"
    with pytest.raises(ValueError, match="compute identity"):
        cache.encode("same")


def test_verified_adapter_requires_actual_observed_identity():
    base = FakeEmbedding()
    adapter = VerifiedHumanEmbeddingAdapter(base, base.human_compute_identity)
    assert adapter.embed(["x"])
    wrong = copy.deepcopy(base.human_compute_identity); wrong["model_revision"] = "different"
    with pytest.raises(ValueError, match="runtime is not verified"):
        VerifiedHumanEmbeddingAdapter(base, wrong)
    class Incomplete:
        embedding_spec = {"model_id": "guessed"}
    with pytest.raises(ValueError, match="runtime is not verified"):
        VerifiedHumanEmbeddingAdapter(Incomplete(), base.human_compute_identity)


def test_lazy_verified_adapter_loads_only_on_future_actual_input_audit():
    expected = FakeEmbedding().human_compute_identity
    class Lazy:
        model_name = expected["model_id"]
        revision = expected["model_revision"]
        runtime_dtype = ""
        embedding_spec = {"model_id": model_name, "model_revision": revision}
        loads = 0
        def _load(self):
            self.loads += 1
            self.runtime_dtype = expected["dtype"]
            self.observed = copy.deepcopy(expected)
        def audit_token_lengths(self, texts):
            return {"max_token_count_before_truncation": len(texts[0]), "max_length": 128}
        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]
    base = Lazy()
    adapter = VerifiedHumanEmbeddingAdapter(base, expected, verify_callback=lambda provider: provider.observed)
    assert base.loads == 0 and adapter.human_runtime_verified is False
    cache = ImmutableHumanVectors(adapter, {"compute_identity": expected})
    assert cache.encode("literal text") == [1.0, 0.0]
    assert base.loads == 1 and adapter.human_runtime_verified is True
    base.observed["lane"] = "drifted"
    with pytest.raises(ValueError, match="runtime is not verified"):
        cache.encode("literal text")


def test_build_accounting_has_immutable_history_and_warm_reuse(tmp_path):
    corpus = fixture_corpus()
    embedding = FakeEmbedding()
    snapshot, _ = build(corpus, embedding=embedding, vector_cache_root=tmp_path/"vectors",
                         output_path=tmp_path/"bundle.json")
    first = read_json(tmp_path/"bundle.encoding-receipt.json")
    assert first["generated_text_requests"] == 0 and first["cache_condition"] == "cold"
    assert first["fee"] == "unknown" and first["unique_input_texts"] == 1
    second_snapshot, _ = build(corpus, embedding=embedding, vector_cache_root=tmp_path/"vectors",
                         output_path=tmp_path/"bundle.json")
    second = read_json(tmp_path/"bundle.encoding-receipt.json")
    assert first["immutable_receipt"] != second["immutable_receipt"]
    assert read_json(first["immutable_receipt"]["path"])["cache_condition"] == "cold"
    assert second["cache_condition"] == "warm" and second["embedding"]["encoded_texts"] == 0
    assert snapshot == second_snapshot


def test_production_lazy_adapter_binds_attention_and_capacity_before_cache(tmp_path):
    expected = {k: v for k, v in FakeEmbedding().human_compute_identity.items() if k != "offline_fixture"}
    expected.update(attention="sdpa", batch_size=1, max_length=2048,
                    input_contract="complete-input-no-truncation-v2")
    class LazyProduction:
        model_name = expected["model_id"]
        revision = expected["model_revision"]
        runtime_dtype = ""
        loads, encodes = 0, 0
        def _load(self):
            self.loads += 1
            self.runtime_dtype = expected["dtype"]
            self.observed = copy.deepcopy(expected)
        def audit_token_lengths(self, texts):
            return {"max_token_count_before_truncation": len(texts[0]), "max_length": 2048}
        def embed(self, texts):
            self.encodes += 1
            return [[1.0, 0.0] for _ in texts]
    base = LazyProduction()
    incomplete = {k: v for k, v in expected.items() if k != "attention"}
    with pytest.raises(ValueError, match="incomplete frozen identity"):
        VerifiedHumanEmbeddingAdapter(base, incomplete)
    adapter = VerifiedHumanEmbeddingAdapter(base, expected, verify_callback=lambda p: p.observed)
    vectors = ImmutableHumanVectors(adapter, {"compute_identity": expected}, tmp_path)
    vectors.encode("literal")
    assert base.loads == 1 and base.encodes == 1
    base.observed["attention"] = "eager"
    with pytest.raises(ValueError, match="runtime is not verified"):
        vectors.encode("literal")
    assert base.encodes == 1  # drift is rejected before even a cache hit is returned
