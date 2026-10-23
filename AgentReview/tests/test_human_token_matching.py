"""Exact chat deltas, literal source prefixes, and fixed complete output budgets."""
import hashlib

import pytest

from agentreview.research_v2.human_memory_runtime import render_fragments
from agentreview.research_v2.human_token_matching import match_human_memory_tokens


def result(text, source_id="source"):
    fragments = [] if not text else [{"source_id": source_id, "field": "value.review", "start": 0,
        "end": len(text), "text": text, "text_sha256": hashlib.sha256(text.encode()).hexdigest()}]
    return {"text": render_fragments(fragments), "fragments": fragments, "provenance": {}}


def messages(text):
    return [{"role": "system", "content": "frozen"},
            {"role": "user", "content": "PAPER\n" + ("MEMORY\n"+text if text else "") + "\nS2"}]


def chat_count(value):
    # Includes wrapper and boundary effects beyond the independent text block.
    return 11 + sum(len(x["content"]) for x in value)


def match(a, b, **kw):
    return match_human_memory_tokens(a, b, render_messages=messages,
        count_chat_tokens=chat_count, count_text_tokens=len,
        model_context=10000, output_tokens=1000, **kw)


def test_matching_uses_final_chat_delta_and_block_not_min_supply():
    report = match(result("a"*70), result("b"*29))
    assert report["t"] > 0
    assert report["after"][0]["delta_tokens"] == report["after"][1]["delta_tokens"] == report["t"]
    assert report["after"][0]["block_tokens"] <= 2048
    assert report["after"][0]["delta_tokens"] != report["after"][0]["block_tokens"]
    assert report["left"]["fragments"][0]["text"] in "a"*70
    assert report["right"]["fragments"][0]["text"] in "b"*29
    assert report["before"][0]["body_tokens"] == 70


def test_empty_role_returns_explicit_joint_zero_without_dropping_paper():
    report = match(result("some real text"), result(""))
    assert report["matched"] and report["t"] == 0
    assert not report["effective_nonzero_pair"]
    assert report["zero_reason"] == "one_or_both_roles_have_no_usable_memory"
    assert report["messages_left"] == report["messages_right"] == messages("")


def test_different_achievable_counts_never_pass_as_approximate_match():
    def parity_chat(value):
        text = value[-1]["content"]
        return len(text)*2 + (int("aaaa" in text) if "MEMORY" in text else 0)
    a, b = result("a"*4), result("b"*4)
    report = match_human_memory_tokens(a, b, render_messages=messages,
        count_chat_tokens=parity_chat, count_text_tokens=len,
        model_context=10000, output_tokens=1000, max_options=2)
    assert report["t"] == 0 and "no_common_nonzero" in report["zero_reason"]


def test_actual_model_context_reserves_unchanged_output_before_dispatch():
    baseline = chat_count(messages(""))
    with pytest.raises(ValueError, match="preserve frozen output"):
        match_human_memory_tokens(result("a"), result("b"), render_messages=messages,
            count_chat_tokens=chat_count, count_text_tokens=len,
            model_context=baseline+999, output_tokens=1000)
    report = match_human_memory_tokens(result("a"*200), result("b"*200), render_messages=messages,
        count_chat_tokens=chat_count, count_text_tokens=len,
        model_context=baseline+1000+100, output_tokens=1000)
    assert all(x["input_tokens"]+1000 <= baseline+1100 for x in report["after"])
    assert all(x["output_tokens"] == 1000 for x in report["after"])


def test_rendered_block_cap_independent_of_chat_delta():
    def compressed_chat(value):
        return 100 + sum(len(x["content"])//4 for x in value)
    report = match_human_memory_tokens(result("a"*300), result("b"*300), render_messages=messages,
        count_chat_tokens=compressed_chat, count_text_tokens=len,
        model_context=10000, output_tokens=1000, memory_cap=100)
    assert all(x["block_tokens"] <= 100 and 0 <= x["delta_tokens"] <= 100 for x in report["after"])


def test_bounded_deterministic_search_and_no_padding():
    a, b = result("α"*1000), result("字"*900)
    first, second = match(a, b, max_options=32), match(a, b, max_options=32)
    assert first == second
    assert all(x <= 32 for x in first["options_considered"])
    for output, source in ((first["left"], "α"*1000), (first["right"], "字"*900)):
        assert not output["fragments"] or source.startswith(output["fragments"][0]["text"])


def test_rewritten_or_hash_mismatched_input_cannot_enter_matching():
    a = result("original"); a["fragments"][0]["text"] = "rewritten"
    with pytest.raises(ValueError, match="provenance"):
        match(a, result("text"))


def test_large_literal_inputs_bound_total_prefix_work_not_only_option_count():
    # Explicit offline counter models a very compressible string, not a real
    # tokenizer and not a true-model token receipt.
    from agentreview.research_v2.human_token_matching import MAX_PREFIX_SEARCH_CODEPOINTS
    a, b = result('a'*10000), result('b'*10000)
    report = match_human_memory_tokens(a, b, render_messages=messages,
        count_chat_tokens=lambda m: 10+sum(len(x['content'])//20 for x in m),
        count_text_tokens=lambda t: len(t)//20,
        model_context=10000, output_tokens=1000, max_options=16384)
    assert max(report['options_considered'])*10000 <= MAX_PREFIX_SEARCH_CODEPOINTS
    assert report == match_human_memory_tokens(a,b,render_messages=messages,
        count_chat_tokens=lambda m: 10+sum(len(x['content'])//20 for x in m),
        count_text_tokens=lambda t: len(t)//20,
        model_context=10000, output_tokens=1000, max_options=16384)
