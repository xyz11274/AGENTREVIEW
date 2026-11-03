"""Frozen human review policy retains current-paper-only S2; it cannot evolve."""
import pytest

from agentreview.research_v2.human_organization import (
    HumanOrganizationError, SEED_PATH, validate_organize_only_candidate,
)
from agentreview.research_v2.program_checks import REVIEW_PLAN_PROTOCOL, program_capability_manifest, static_check
from agentreview.reviewer_runtime.sandbox import SandboxError, SandboxSession, _validated_review_plan
from agentreview.reviewer_runtime.toolkit import MemoryToolkit


def candidate(tmp_path, code):
    path = tmp_path / 'program.py'
    path.write_text(code)
    return path


def test_current_paper_capability_is_scoped_traced_and_single_use():
    toolkit = MemoryToolkit(s2_retrieval_pool={
        'p1': [{'paperId': 's1', 'title': 'First'}, {'paper_id': 's2', 'title': 'Second'}],
        'p2': [{'paperId': 'other', 'title': 'Other paper'}],
    })
    with pytest.raises(RuntimeError, match='requires paper_scope'):
        toolkit.retrieve_current_s2()
    with toolkit.paper_scope('p1::QUAL'):
        with pytest.raises(ValueError, match='between 1 and 5'):
            toolkit.retrieve_current_s2(limit=0)
        selected = toolkit.retrieve_current_s2(limit=2)
        assert [value.get('paperId') or value.get('paper_id') for value in selected] == ['s1', 's2']
        assert toolkit.s2_trace_snapshot() == {'paper_id': 'p1', 'calls': [{'requested_limit': 2, 'result_ids': ['s1', 's2']}]}
        with pytest.raises(RuntimeError, match='one call per paper scope'):
            toolkit.retrieve_current_s2(limit=1)
        with pytest.raises(PermissionError, match='currently reviewed'):
            toolkit.retrieve_s2('p2')
    with toolkit.paper_scope('p2'):
        assert toolkit.retrieve_current_s2(limit=1)[0]['paperId'] == 'other'
    assert toolkit.resource_snapshot()['s2_call_count'] == 2


def test_fixed_human_seed_returns_strict_frozen_plan():
    toolkit = MemoryToolkit(s2_retrieval_pool={'p1': [{'paperId': 's1'}, {'paperId': 's2'}]})
    with SandboxSession(str(SEED_PATH), toolkit, require_bubblewrap=True) as worker:
        query = worker.program_interface().Query('Evaluation paper', 'QUAL')
        with toolkit.paper_scope('p1'):
            with toolkit.operation('review_plan', max_llm_calls=0, allowed_capabilities={'retrieve_current_s2'}):
                plan = worker.plan_review(query, 'Historical reference data')
    assert plan['protocol'] == REVIEW_PLAN_PROTOCOL and plan['s2_disposition'] == 'use'
    assert plan['selected_s2_ids'] == ['s1', 's2']
    assert set(plan['context_order']) == {'memory', 's2', 'strategy'}
    assert toolkit.s2_trace_snapshot()['calls'][0]['result_ids'] == ['s1', 's2']
    assert toolkit.resource_snapshot()['s2_call_count'] == 1


def test_fixed_seed_records_consulted_no_use_for_unidentified_results():
    toolkit = MemoryToolkit(s2_retrieval_pool={'p1': [{'title': 'No ID'}]})
    with SandboxSession(str(SEED_PATH), toolkit, require_bubblewrap=True) as worker:
        query = worker.program_interface().Query('paper', 'ORIG')
        with toolkit.paper_scope('p1'):
            plan = worker.plan_review(query, '')
    assert plan['s2_disposition'] == 'consulted_no_use' and plan['selected_s2_ids'] == []


def test_host_rejects_non_dict_plan():
    with pytest.raises(SandboxError, match='must return a dict'):
        _validated_review_plan([])


@pytest.mark.parametrize('replacement', [
    'return []',
    'toolkit.embed(["forbidden"])\n    evidence = []',
    'alias = toolkit\n    evidence = alias.db',
    'evidence = toolkit.retrieve_s2("different-paper", limit=5)',
])
def test_policy_changes_are_rejected_before_candidate_execution(tmp_path, replacement):
    code = SEED_PATH.read_text().replace('evidence = toolkit.retrieve_current_s2(limit=5)', replacement, 1)
    with pytest.raises(HumanOrganizationError):
        SandboxSession(str(candidate(tmp_path, code)), MemoryToolkit(), require_bubblewrap=True)


def test_organizer_cannot_mutate_s2_policy_or_global_objects(tmp_path):
    for statement in ('plan_review.cache = source.fields', 'self.toolkit.retrieve_current_s2()',
                      'KnowledgeBase.policy = source.source_id'):
        code = SEED_PATH.read_text().replace('        terms = {', '        ' + statement + '\n        terms = {')
        with pytest.raises(HumanOrganizationError):
            validate_organize_only_candidate(candidate(tmp_path, code))


def test_human_seed_has_stable_program_and_component_manifests():
    source = SEED_PATH.read_text()
    assert static_check(source) == []
    assert program_capability_manifest(path=SEED_PATH) == program_capability_manifest(code=source)


def test_manifest_distinguishes_policy_and_organization_but_policy_is_frozen(tmp_path):
    source = SEED_PATH.read_text()
    baseline = program_capability_manifest(code=source)
    code = source.replace('seed_always_consult_top5', 'different_policy', 1)
    changed_policy = program_capability_manifest(code=code)
    assert baseline['policy_ast_sha256'] != changed_policy['policy_ast_sha256']
    assert baseline['memory_ast_sha256'] == changed_policy['memory_ast_sha256']
    with pytest.raises(HumanOrganizationError, match='only KnowledgeBase.organize'):
        validate_organize_only_candidate(candidate(tmp_path, code))
    code = source.replace('"group": "paragraph"', '"group": "segment"', 1)
    changed_memory = program_capability_manifest(code=code)
    assert baseline['policy_ast_sha256'] == changed_memory['policy_ast_sha256']
    assert baseline['memory_ast_sha256'] != changed_memory['memory_ast_sha256']
    validate_organize_only_candidate(candidate(tmp_path, code))


@pytest.mark.parametrize('old,new,error', [
    ('def plan_review(', 'def choose_review(', 'exactly one top-level plan_review'),
    ('toolkit.retrieve_current_s2(limit=5)', 'toolkit.retrieve_s2("p1", limit=5)', 'host-only capability'),
    ('def plan_review(toolkit, query, memory_context):', 'def helper():\n    return 2\n\ndef plan_review(toolkit, query, memory_context):', 'helper functions'),
    ('import re', 'import re\nimport time', 'Import is not allowed: time'),
    ('def plan_review(toolkit, query, memory_context):', 'def plan_review(toolkit, query, memory_context):\n    _ = KnowledgeBase', 'independent from Memory classes'),
    ('        terms = {', '        _ = plan_review\n        terms = {', 'independent from plan_review'),
    ('def plan_review(toolkit, query, memory_context):', 'def plan_review(toolkit, query, memory_context):\n    alias = toolkit', 'direct retrieve_current_s2'),
    ('def plan_review(toolkit, query, memory_context):', 'def plan_review(toolkit, query, memory_context):\n    alias = query', 'canonical query_text'),
])
def test_static_policy_boundaries_still_have_specific_errors(old, new, error):
    errors = static_check(SEED_PATH.read_text().replace(old, new, 1))
    assert any(error in message for message in errors), errors
