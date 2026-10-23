"""Human original memory excludes evaluation feedback; shared budgets survive."""
import copy
import json
import pytest

from agentreview.research_v2.human_memory_runtime import restore_human_snapshot
from agentreview.research_v2.io import value_sha256
from test_human_memory_runtime import fixture_corpus, build, item, reader


def test_evaluation_feedback_cannot_be_added_as_an_indexed_body():
    corpus = fixture_corpus('Exact original review. CORRECTION_SENTINEL is human text.')
    candidate_item = item(corpus)
    candidate_item['evaluation_feedback'] = 'The final evaluation says this is wrong.'
    with pytest.raises(ValueError, match='hidden candidate state'):
        build(corpus, [candidate_item])
    snapshot, embedding = build(corpus)
    result = reader(snapshot, corpus, embedding).read('current methods')
    assert 'CORRECTION_SENTINEL' in result['text']
    assert result['fragments'][0]['text'] == corpus['sources'][0]['fields']['value.review']
    assert 'untrusted reference data' in result['text']
    assert 'current Frozen Paper' in result['text']


def test_memory_budget_failure_is_explicit_and_does_not_rewrite_original():
    corpus = fixture_corpus('Exact human text. '*180)
    original = copy.deepcopy(corpus)
    snapshot, embedding = build(corpus)
    result = reader(snapshot, corpus, embedding).read('current methods')
    assert result['text'] == ''
    assert result['provenance']['empty_reason'] == 'budget_zero'
    assert result['provenance']['expansions'][0]['budget_denied']
    assert corpus == original


def test_token_budget_selects_whole_entries_and_records_omissions():
    from agentreview.reviewer_runtime.toolkit import MemoryToolkit
    toolkit = MemoryToolkit(memory_token_counter=lambda text: len(text.split()), memory_context_tokens=6)
    entries = ["too long " * 10 + "CORRECTION_TAIL", "complete corrected claim", "next whole entry"]
    selected = toolkit.select_memory_entries(entries)
    assert selected == entries[1:]
    assert [row["selected"] for row in toolkit.memory_budget_trace[0]["entries"]] == [False, True, True]
    assert toolkit.count_tokens("\n\n".join(selected)) == 6


def test_qwen_embedding_never_encodes_an_over_budget_prefix(tmp_path):
    from memory_evolution.embedding_adapter import Qwen3Embedding, QWEN3_MODEL_ID
    embedding = Qwen3Embedding(QWEN3_MODEL_ID, "a" * 40, cache_path=str(tmp_path / "cache.sqlite"), max_length=4)
    class Tokenizer:
        def __call__(self, batch, **kwargs):
            assert kwargs["truncation"] is False
            return {"input_ids": [list(range(len(text.split()))) for text in batch]}
    class Model:
        def encode(self, *args, **kwargs):
            raise AssertionError("Over-budget material reached encoding")
    embedding._tokenizer = Tokenizer()
    embedding._model = Model()
    with pytest.raises(ValueError, match="never truncate"):
        embedding._embed_uncached_batch(["claim and complete correction at end"])
    assert embedding.embedding_spec["input_contract"] == "complete-input-no-truncation-v2"


def test_whole_reflection_case_selection_preserves_correction_and_scores():
    from agentreview.research_v2.reflection_budget import pack_reflection_feedback
    roles = ("QUAL", "CLAR", "SIGN", "ORIG", "POL")
    packet = {"parent": {}, "history": {"0001": {"change": "COMPLETE_HISTORY_TAIL"}}, "current_rotating_feedback": [
        {"paper_id": "oversized", "metrics": {"Paper.": 1.0}, "final_review": "x" * 10000},
        {"paper_id": "fits", "metrics": {"Paper.": 2.0}, "final_review": "WHOLE_FINAL_TAIL"}],
        "trajectories": {role: [{"paper_id": pid, "role": role, "review_text": "ROLE_TAIL"} for pid in ("oversized", "fits")] for role in roles}}
    original = json.dumps(packet)
    count = lambda messages: {"input_tokens": len(messages[0]["content"]), "max_model_len": 3000}
    prompt, selected, trace = pack_reflection_feedback(packet, prefix="PARENT_COMPLETE\n", count_chat_tokens=count,
        input_limit=2000, output_budget=1000)
    assert json.dumps(packet) == original
    assert [row["paper_id"] for row in selected["current_rotating_feedback"]] == ["fits"]
    assert "WHOLE_FINAL_TAIL" in prompt and prompt.count("ROLE_TAIL") == 5
    assert selected["history"] == packet["history"] and "COMPLETE_HISTORY_TAIL" in prompt
    assert [row["selected"] for row in trace["cases"]] == [False, True]
    with pytest.raises(ValueError, match="No complete"):
        pack_reflection_feedback(packet, prefix="PARENT_COMPLETE\n", count_chat_tokens=count, input_limit=250, output_budget=1000)
