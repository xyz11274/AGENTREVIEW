"""Frozen human review output capacity; no silently shortened output allowance."""
import pytest

from agentreview.research_v2.human_token_matching import match_human_memory_tokens
from agentreview.research_v2.token_accounting import available_output_tokens
from test_human_token_matching import result, messages, chat_count


def test_human_matching_preserves_complete_input_and_fixed_output_budget():
    baseline = chat_count(messages(''))
    report = match_human_memory_tokens(result('human evidence '*30),result('other guidance '*30),
        render_messages=messages, count_chat_tokens=chat_count, count_text_tokens=len,
        model_context=baseline+1000+600, output_tokens=1000)
    assert all(v['output_tokens'] == 1000 for v in report['after'])
    assert all(v['input_tokens']+1000 <= baseline+1600 for v in report['after'])
    assert all(m[1]['content'].endswith('\nS2') for m in (report['messages_left'],report['messages_right']))


def test_human_empty_prompt_exhaustion_rejected_before_any_generation():
    baseline = chat_count(messages(''))
    with pytest.raises(ValueError, match='preserve frozen output'):
        match_human_memory_tokens(result('evidence'),result('guidance'), render_messages=messages,
            count_chat_tokens=chat_count,count_text_tokens=len,
            model_context=baseline+999,output_tokens=1000)


def test_generic_capacity_utility_does_not_trim_any_input():
    # Generic capacity arithmetic remains useful outside the frozen human
    # specialist dispatch. It is not permission to lower human output quotas.
    assert available_output_tokens({'input_tokens':95,'max_model_len':100},20) == 5
    assert available_output_tokens({'input_tokens':70,'max_model_len':100},20) == 20


@pytest.mark.parametrize('input_tokens',[100,101])
def test_model_context_exhaustion_stays_explicit(input_tokens):
    with pytest.raises(ValueError, match='never truncated'):
        available_output_tokens({'input_tokens':input_tokens,'max_model_len':100},20)


@pytest.mark.parametrize('maximum',[0,-1,True,None])
def test_invalid_output_allowance_is_not_replaced_by_a_default(maximum):
    with pytest.raises(ValueError, match='positive integer'):
        available_output_tokens({'input_tokens':10,'max_model_len':100},maximum)
