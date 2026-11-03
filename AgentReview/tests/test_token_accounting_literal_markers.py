"""Literal marker regression, including immutable observations from 13 API probes."""
import copy
import json
from pathlib import Path

import pytest
from tokenizers import Tokenizer

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2 import token_accounting as accounting
from agentreview.research_v2.vendor.deepseek_v41 import encoding


REPO = Path(__file__).resolve().parents[2]
OBSERVATIONS = REPO / "artifacts/human-smallflow-1030-20261029"
RECEIPTS = [
    *[("generation-ready", name) for name in (
        "empty_memory", "max_memory", "long_paper", "reference_normal", "reference_adversarial")],
    *[("token-framing-probes", name) for name in (
        "empty_memory_end_variant", "minimal_X", "minimal_fence_lf", "reference_normal_end_variant")],
    *[("literal-marker-probes", name) for name in (
        "qual_without_literal_think", "minimal_think", "minimal_end_think", "minimal_user_marker")],
]


@pytest.mark.parametrize("group,name", RECEIPTS)
def test_captured_api_prompt_tokens_match_without_rewriting_requests(group, name):
    directory = OBSERVATIONS / group / name
    if not directory.is_dir():
        pytest.skip("Local historical API receipts are not distributed with every checkout")
    request = json.loads((directory / "request.json").read_text())
    response = json.loads((directory / "response.json").read_text())
    messages = request["messages"]
    before = copy.deepcopy(request)
    config = ModelConfig(enable_thinking=request["payload"]["extra_body"]["thinking"]["type"] == "enabled")
    assert accounting.count_chat_tokens(messages, config)["input_tokens"] == response["usage"]["prompt_tokens"]
    assert request == before


@pytest.mark.parametrize("body,expected", [
    ("Reply OK. X", 12),
    ("Reply OK. ```\n", 12),
    ("Reply OK. <think>", 14),
    ("Reply OK. </think>", 14),
    ("Reply OK. <｜User｜>", 16),
])
def test_minimal_observed_marker_counts_are_not_a_constant_offset(body, expected):
    messages = [{"role": "system", "content": body}, {"role": "user", "content": "Reply OK."}]
    before = copy.deepcopy(messages)
    assert accounting.count_chat_tokens(messages, ModelConfig())["input_tokens"] == expected
    assert messages == before


def ordinary_reference():
    definition = json.loads((accounting.ROOT / "tokenizer.json").read_text())
    definition["added_tokens"] = []
    return Tokenizer.from_str(json.dumps(definition))


def test_text_counter_uses_literal_bpe_for_whole_adjacent_markers_and_batches():
    reference = ordinary_reference()
    texts = ["<think></think>", "x<｜User｜>y", "<｜Assistant｜></think><think>", "plain ordinary text"]
    expected = [len(reference.encode(text, add_special_tokens=False).ids) for text in texts]
    counter = accounting.DeepSeekTextTokenCounter()
    assert [counter(text) for text in texts] == expected
    assert counter.count_batch(texts + texts) == expected + expected
    assert [len(accounting.text_tokenizer().encode(text, add_special_tokens=False).ids) for text in texts] == expected
    # BPE may merge across adjacent literal markers. Splitting them is wrong.
    assert expected[0] < sum(len(reference.encode(text, add_special_tokens=False).ids)
                             for text in ("<think>", "</think>"))


def test_literal_body_counting_has_a_new_identity_without_changing_method():
    identity = accounting.tokenizer_identity()
    assert identity["method"] == "deepseek-v4.1-local-estimate"
    assert identity["literal_body_protocol"] == "typed-template-controls-raw-bpe-v1"


@pytest.mark.parametrize("thinking", [False, True])
def test_only_template_positions_can_emit_control_ids_and_prefix_body_bpe_stays_whole(thinking):
    messages = [
        {"role": "system", "content": "<think></think>x<｜User｜>y"},
        {"role": "user", "content": "<｜Assistant｜><think></think><｜end▁of▁sentence｜>"},
    ]
    before = copy.deepcopy(messages)
    raw = ordinary_reference()
    structural = accounting._structure_tokenizer()
    mode = "thinking" if thinking else "chat"
    # The upstream thinking-effort prefix is ordinary text directly adjoining
    # the system body, so the reference encodes them together without a split.
    system = encoding.render_reasoning_effort(0, mode, "high") + messages[0]["content"]
    expected = [structural.token_to_id(encoding.bos_token),
                structural.token_to_id(encoding.SYSTEM_SP_TOKEN)]
    expected += raw.encode(system, add_special_tokens=False).ids
    expected += [structural.token_to_id(encoding.USER_SP_TOKEN)]
    expected += raw.encode(messages[1]["content"], add_special_tokens=False).ids
    expected += [structural.token_to_id(encoding.ASSISTANT_SP_TOKEN),
                 structural.token_to_id(encoding.thinking_start_token if thinking else encoding.thinking_end_token)]
    actual = accounting._typed_chat_token_ids(messages, ModelConfig(enable_thinking=thinking))
    assert actual == expected
    assert messages == before
    reserved = {item["id"] for item in json.loads((accounting.ROOT / "tokenizer.json").read_text())["added_tokens"]}
    assert sum(token in reserved for token in actual) == 5


@pytest.mark.parametrize("thinking", [False, True])
def test_unmarked_conversations_keep_the_original_upstream_count(thinking):
    messages = [{"role": "system", "content": "Methods and experiments.\n"},
                {"role": "user", "content": "Explain the numerical evidence.\n"}]
    mode = "thinking" if thinking else "chat"
    upstream = encoding.encode_messages(copy.deepcopy(messages), thinking_mode=mode, reasoning_effort="high")
    previous = len(accounting._structure_tokenizer().encode(upstream, add_special_tokens=False).ids)
    assert accounting.count_chat_tokens(messages, ModelConfig(enable_thinking=thinking))["input_tokens"] == previous


@pytest.mark.parametrize("thinking", [False, True])
def test_empty_message_tokenizer_warmup_retains_the_upstream_bos(thinking):
    config = ModelConfig(enable_thinking=thinking)
    bos = accounting._structure_tokenizer().token_to_id(encoding.bos_token)
    assert accounting._typed_chat_token_ids([], config) == [bos]
    assert accounting.count_chat_tokens([], config)["input_tokens"] == 1


@pytest.mark.parametrize("unsupported", [
    {"role": "user", "content": [{"type": "text", "text": "body"}]},
    {"role": "system", "content": "body", "tools": [{"type": "function"}]},
    {"role": "tool", "content": "body", "tool_call_id": "call-1"},
])
def test_unimplemented_message_shapes_fail_closed_instead_of_dropping_data(unsupported):
    before = copy.deepcopy(unsupported)
    with pytest.raises(ValueError, match="supported flat text messages"):
        accounting.count_chat_tokens([unsupported], ModelConfig())
    assert unsupported == before
