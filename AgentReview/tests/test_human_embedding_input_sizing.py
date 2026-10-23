"""Local sizing is honest about overcapacity and observation identity."""
import pytest

from agentreview.research_v2.human_review_source import text_sha256
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json
from size_human_embedding_inputs import size


def sizing_inputs(tmp_path):
    from tokenizers import Tokenizer, models, pre_tokenizers
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0, "one": 1}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer_path = tmp_path / "TEST_ONLY_tokenizer.json"
    tokenizer.save(str(tokenizer_path))
    text = "one one one"
    corpus_path = atomic_write_json(tmp_path / "TEST_ONLY_bound_plan_source.json", {
        "status": "admitted", "corpus_id": "TEST_ONLY_UNIT_CAPTURE_NOT_A_FORMAL_CORPUS",
        "sources": [{"source_id": "TEST_ONLY_source", "source_sha256": "a" * 64,
                     "fields": {"value.review": text}}]})
    plan_path = atomic_write_json(tmp_path / "TEST_ONLY_plan.json", {
        "source_corpus": {"path": str(corpus_path), "sha256": file_sha256(corpus_path)},
        "corpus_id": "TEST_ONLY_UNIT_CAPTURE_NOT_A_FORMAL_CORPUS", "unique_embedding_inputs_S": 1,
        "plans": [{"source_id": "TEST_ONLY_source", "source_sha256": "a" * 64,
                   "item_id": "TEST_ONLY_item", "field": "value.review", "start": 0, "end": len(text),
                   "text_sha256": text_sha256(text)}],
        "unique_inputs": [{"text_utf8_sha256": text_sha256(text)}]})
    observed = atomic_write_json(tmp_path / "TEST_ONLY_observed.json", {"test_only": True, "health": {
        "config_sha256": {"tokenizer.json": file_sha256(tokenizer_path)}, "max_input_tokens": 3,
        "embedding_terminal_token": "<|endoftext|>", "embedding_terminal_token_id": 151643}})
    return {"plan_path": plan_path, "tokenizer_path": tokenizer_path,
            "tokenizer_sha256": file_sha256(tokenizer_path), "observation_path": observed,
            "output_path": tmp_path / "result.json", "capacity": 3}


def test_all_overcapacity_inputs_are_reported_without_silent_truncation(tmp_path):
    arguments = sizing_inputs(tmp_path)
    result = read_json(size(**arguments))
    assert result["unique_inputs_S"] == 1
    assert result["max_tokens"] == 4
    assert len(result["overcapacity_inputs"]) == 1
    assert result["all_inputs_within_observed_capacity"] is False
    assert result["actual_encoding_requests"] == result["network_requests"] == result["truncations"] == 0
    assert result["formal_compute_admission"].startswith("pending")


def test_observed_capacity_and_tokenizer_must_match_exactly(tmp_path):
    arguments = sizing_inputs(tmp_path)
    arguments["capacity"] = 999
    with pytest.raises(ValueError, match="differs from actual observed"):
        size(**arguments)
