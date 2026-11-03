import copy
import hashlib

import pytest

from agentreview.research_v2.constants import ROLES
from agentreview.research_v2.human_memory_runtime import render_fragments
from agentreview.research_v2.human_comparison import (
    human_read_identity, match_prepared_human_reviews, replay_human_comparison,
    prepare_human_comparison, validate_human_comparison_record,
)
from agentreview.research_v2.io import value_sha256


def prepared(text, candidate="fixed", role="QUAL", paper_id="paper", session="first"):
    fragments = [] if not text else [{"source_id": "source", "field": "value.review",
        "start": 0, "end": len(text), "text": text,
        "text_sha256": hashlib.sha256(text.encode()).hexdigest()}]
    block = render_fragments(fragments)
    read = {"text": block, "fragments": fragments, "query": "same frozen query",
        "provenance": {"binding": {"snapshot_id": candidate, "program_identity": {"source": candidate},
            "corpus_id": "same-corpus", "role": role, "current_paper_id": paper_id,
            "session_id": session}, "summary_enabled": False, "hits": [],
            "embedding_accounting": {"cache_hits": 0}}}
    parts = {"paper": "FROZEN PAPER", "memory": block, "s2": "FROZEN S2", "strategy": "FIXED"}
    order = list(parts)
    messages = [{"role": "system", "content": "fixed system"},
                {"role": "user", "content": "\n\n".join(parts[k] for k in order if parts[k])}]
    return {"messages": messages, "retrieval_provenance": {
        "memory": {"human_read": read, "context": block}, "assembly": {
            "render_parts": {"message_index": 1, "separator": "\n\n", "order": order, "parts": parts},
            "prompt_sha256": value_sha256(messages)}}}


def text_count(text):
    return len(text)


def chat_count(messages):
    return 7 + sum(len(x["content"]) for x in messages)


KW = {"count_chat_tokens": chat_count, "count_text_tokens": text_count,
      "model_context": 10000, "output_tokens": 1000, "max_options": 128}


def test_complete_pair_prepares_then_replays_fresh_session_same_raw_content():
    left, right = prepared("a"*50), prepared("b"*29, "evolved")
    record = match_prepared_human_reviews(left, right, paper_id="paper", role="QUAL", **KW)
    assert record["match"]["t"] > 0
    fresh = prepared("a"*50, session="new-random-session")
    fresh["retrieval_provenance"]["memory"]["human_read"]["provenance"]["embedding_accounting"]["cache_hits"] = 1
    replayed = replay_human_comparison(record, fresh, arm="F", paper_id="paper", role="QUAL")
    assert replayed["messages"] == record["arms"]["F"]["matched_messages"]
    assert validate_human_comparison_record(record) == record


def test_different_base_prompt_or_mutated_raw_read_is_rejected():
    left, right = prepared("a"*30), prepared("b"*30, "evolved")
    right["messages"][0]["content"] = "different strategy"
    right["retrieval_provenance"]["assembly"]["prompt_sha256"] = value_sha256(right["messages"])
    with pytest.raises(ValueError, match="same P0"):
        match_prepared_human_reviews(left, right, paper_id="paper", role="QUAL", **KW)
    right = prepared("b"*30, "evolved")
    record = match_prepared_human_reviews(left, right, paper_id="paper", role="QUAL", **KW)
    with pytest.raises(ValueError, match="raw read or messages"):
        replay_human_comparison(record, prepared("new literal body"), arm="F")
    changed = copy.deepcopy(record); changed["arms"]["F"]["matched_messages"][0]["content"] = "corrupt"
    with pytest.raises(ValueError, match="record identity"):
        replay_human_comparison(changed, left, arm="F")


def test_complete_cohort_keeps_empty_roles_and_requires_all_pairs():
    pairs = [{"paper_id": "paper", "role": role,
              "left_prepared": prepared("a"*20, role=role),
              "right_prepared": prepared("" if role == "POL" else "b"*20, "evolved", role=role)}
             for role in ROLES]
    table = prepare_human_comparison(pairs, expected_paper_ids=["paper"], **KW)
    assert table["paper_ids"] == ["paper"] and table["pair_count"] == 5
    assert table["zero_pairs"] == 1 and table["nonzero_pairs"] == 4
    assert table["pairs"][-1]["match"]["t"] == 0
    with pytest.raises(ValueError, match="all five roles"):
        prepare_human_comparison(pairs[:-1], expected_paper_ids=["paper"], **KW)


def test_read_identity_includes_snapshot_and_source_but_not_handles():
    a = prepared("literal")["retrieval_provenance"]["memory"]["human_read"]
    a["provenance"]["hits"] = [{"handle": "old", "item_id": "stable", "score": 1.0}]
    b = copy.deepcopy(a)
    b["provenance"]["binding"]["session_id"] = "new"
    b["provenance"]["hits"][0]["handle"] = "new"
    assert human_read_identity(a) == human_read_identity(b)
    b["provenance"]["binding"]["snapshot_id"] = "changed"
    assert human_read_identity(a) != human_read_identity(b)


def test_renderer_must_reproduce_exact_host_memory_location():
    left, right = prepared("left"), prepared("right", "evolved")
    left["retrieval_provenance"]["assembly"]["render_parts"]["parts"]["memory"] = "forged"
    with pytest.raises(ValueError, match="exact raw read"):
        match_prepared_human_reviews(left, right, paper_id="paper", role="QUAL", **KW)


def test_primary_pair_rejects_different_corpus_even_if_empty_base_is_identical():
    left, right = prepared("left"), prepared("right", "evolved")
    right["retrieval_provenance"]["memory"]["human_read"]["provenance"]["binding"]["corpus_id"] = "different"
    with pytest.raises(ValueError, match="same corpus"):
        match_prepared_human_reviews(left, right, paper_id="paper", role="QUAL", **KW)


def test_actual_runtime_reads_replay_after_new_session_and_vector_cache_reuse(tmp_path):
    from test_human_memory_runtime import fixture_corpus, build, item, reader
    corpus = fixture_corpus("a"*400)
    fixed, embedding = build(corpus, vector_cache_root=tmp_path)
    evolved, _ = build(corpus, [item(corpus, 180, 200)], embedding=embedding,
                       vector_cache_root=tmp_path)

    def invocation(snapshot):
        raw = reader(snapshot, corpus, embedding, vector_cache_root=tmp_path).read("same frozen query")
        value = prepared("", paper_id="new-paper")
        value["retrieval_provenance"]["memory"] = {"human_read": raw, "context": raw["text"]}
        assembly = value["retrieval_provenance"]["assembly"]
        assembly["render_parts"]["parts"]["memory"] = raw["text"]
        parts = assembly["render_parts"]["parts"]
        value["messages"][1]["content"] = "\n\n".join(parts[k] for k in assembly["render_parts"]["order"] if parts[k])
        assembly["prompt_sha256"] = value_sha256(value["messages"])
        return value

    left, right = invocation(fixed), invocation(evolved)
    record = match_prepared_human_reviews(left, right, paper_id="new-paper", role="QUAL", **KW)
    fresh = invocation(fixed)
    assert human_read_identity(left["retrieval_provenance"]["memory"]) == human_read_identity(fresh["retrieval_provenance"]["memory"])
    assert replay_human_comparison(record, fresh, arm="F")["messages"] == record["arms"]["F"]["matched_messages"]


def test_rehashed_comparison_cannot_replace_matched_source_body_or_token_receipt():
    left, right = prepared('a'*30), prepared('b'*30, 'evolved')
    record = match_prepared_human_reviews(left, right, paper_id='paper', role='QUAL', **KW)
    changed = copy.deepcopy(record)
    matched = changed['arms']['F']['matched_read']
    matched['fragments'][0]['text'] = 'X'*len(matched['fragments'][0]['text'])
    matched['fragments'][0]['text_sha256'] = hashlib.sha256(matched['fragments'][0]['text'].encode()).hexdigest()
    matched['text'] = render_fragments(matched['fragments'])
    changed['record_id'] = value_sha256({k:v for k,v in changed.items() if k != 'record_id'})
    with pytest.raises(ValueError, match='matched|prefix|content'):
        validate_human_comparison_record(changed)
    changed = copy.deepcopy(record)
    changed['match']['t'] += 1
    changed['record_id'] = value_sha256({k:v for k,v in changed.items() if k != 'record_id'})
    with pytest.raises(ValueError, match='matching|quota|receipt'):
        validate_human_comparison_record(changed)


def test_replay_rechecks_actual_tokenizer_and_external_record_identity():
    left, right = prepared('a'*30), prepared('b'*30, 'evolved')
    record = match_prepared_human_reviews(left, right, paper_id='paper', role='QUAL', **KW)
    assert replay_human_comparison(record, left, arm='F', expected_record_id=record['record_id'],
        count_chat_tokens=chat_count, count_text_tokens=text_count)['provenance']['t'] > 0
    with pytest.raises(ValueError, match='accounting differs'):
        replay_human_comparison(record, left, arm='F', count_chat_tokens=lambda m: chat_count(m)+1,
                                count_text_tokens=text_count)
    with pytest.raises(ValueError, match='externally frozen'):
        replay_human_comparison(record, left, arm='F', expected_record_id='different')
