"""The preparatory launcher cannot silently turn pending real texts into admission."""
import hashlib
import json

import pytest

from prepare_human_preflight_offline import (
    ExplicitOfflineEncoder, load_pending_originals, plan_statistics, shadow_corpus,
    shadow_sources, synthetic_matching,
)
from agentreview.research_v2.human_organization import validate_spans
from agentreview.research_v2.human_review_source import validate_corpus
from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256


def pending(tmp_path):
    record = {"id": "TEST_PAPER", "conference": "ICLR", "content": {"title": "Test paper"},
              "reviews": [[["Reviewer", {"scores": {}, "value": {"review": "  Exact 原文.\n"},
                 "summary_of_the_paper": "MUST NOT BECOME INDEX BODY"}]]]}
    raw = tmp_path / "train.jsonl"
    raw.write_text(json.dumps(record, ensure_ascii=False) + "\n")
    row = {"paper_id": "TEST_PAPER", "line": 1, "known_family_key": "proxy",
           "observed_features": {"record_sha256": value_sha256(record), "eligible_review_count": 1}}
    samples = {"admitted": False, "status": "family_audit_pending", "raw_source_sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
               "cohorts": {"offline_acceptance_40": [row], "train_build_125": []}}
    path = atomic_write_json(tmp_path / "samples.json", samples)
    return path, raw


def test_real_original_shadow_never_becomes_formal_corpus(tmp_path):
    path, raw = pending(tmp_path)
    samples, records = load_pending_originals(path, raw)
    sources = shadow_sources(samples["cohorts"]["offline_acceptance_40"], records,
                             raw_path=raw, raw_sha256=samples["raw_source_sha256"])
    assert sources[0]["fields"] == {"value.review": "  Exact 原文.\n"}
    assert sources[0]["family_receipt"]["test_only"] is True
    corpus = shadow_corpus(sources)
    assert corpus["status"] == "offline_fixture"
    with pytest.raises(ValueError, match="cannot enter a formal"):
        validate_corpus(corpus)


def test_pending_raw_integrity_is_verified_before_projection(tmp_path):
    path, raw = pending(tmp_path)
    raw.write_text(raw.read_text().replace("原文", "改写"))
    with pytest.raises(ValueError, match="record identity changed"):
        load_pending_originals(path, raw)


def test_sizing_counts_exact_encoding_bytes_once_across_routes(tmp_path):
    path, raw = pending(tmp_path)
    samples, records = load_pending_originals(path, raw)
    sources = shadow_sources(samples["cohorts"]["offline_acceptance_40"], records,
                             raw_path=raw, raw_sha256=samples["raw_source_sha256"])
    source = sources[0]
    spans = [{"source_id": source["source_id"], "field": "value.review", "start": 0,
              "end": len(source["fields"]["value.review"]), "target_roles": ["ALL"], "group": "paragraph", "order": 0}]
    items = validate_spans(source, spans, allow_offline_fixture=True)
    result = plan_statistics(sources, items, len)
    assert result["unique_embedding_inputs_S"] == 1
    assert result["coverage"]["cross_role_copy_factor"] == 5
    assert result["real_embedding_requests"] == 0
    assert result["token_counts_are_real_embedding_tokens"] is False


def test_real_local_bpe_matching_persists_zero_and_identical_evidence(tmp_path):
    from agentreview.research_v2.human_memory import token_tools
    counter, _ = token_tools()
    result = synthetic_matching(tmp_path, counter)
    assert result["model_calls"] == 0
    assert result["data_scope"] == "synthetic_non_evaluation"
    assert result["nonzero_pairs"] >= 3
    assert result["zero_reasons"]["one_or_both_roles_have_no_usable_memory"] == 2
    assert result["identical_input_pairs"] >= 3
    for case in result["cases"]:
        receipt = read_json(case["receipt"]["path"])
        assert receipt["after"][0]["delta_tokens"] == receipt["after"][1]["delta_tokens"]
        assert all(row["output_tokens"] == 512 for row in receipt["after"])
        assert "before_text" in receipt and "after_text" in receipt


def test_test_encoder_identity_is_explicit_and_no_service_transport():
    encoder = ExplicitOfflineEncoder()
    assert encoder.human_compute_identity["offline_fixture"] is True
    assert "TEST_ONLY" in encoder.human_compute_identity["model_id"]
    assert encoder.embed(["x"]) == encoder.embed(["x"])
