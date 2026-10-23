"""Human-only build/read contract at the real host adapter; offline fixtures."""
import copy

import pytest

from agentreview.research_v2.constants import ROLES
from agentreview.research_v2.human_organization import SEED_PATH
from agentreview.research_v2.io import atomic_write_json, read_json
from agentreview.research_v2.memory import (
    HUMAN_SEED, SEED_NAMES, LegacyMemoryRemovedError, build_memory_snapshot,
    retrieve_memory, seed_program_path, validate_memory_snapshot_artifact,
)
from agentreview.research_v2.models import Paper
from test_human_memory_adapter import build_fixture, retrieve, prepare, NoCompletion


def paper():
    return Paper('new-paper','Current Study','Controlled methods.',
                 'Complete current paper: the learning rate is explicitly stated.')


@pytest.mark.parametrize('seed',['vector_search','llm_summarizer','experience_learner','no_memory'])
def test_old_seed_and_ai_build_rejected_before_any_model_or_artifact_access(seed):
    assert SEED_NAMES == (HUMAN_SEED,)
    with pytest.raises(LegacyMemoryRemovedError, match='removed'):
        seed_program_path(seed)
    with pytest.raises(LegacyMemoryRemovedError, match='AI memory build removed'):
        build_memory_snapshot(seed_kind=seed, completion_client=NoCompletion(), review_paths=['nonexistent'])


def test_human_enabled_and_n_share_frozen_role_policy_and_s2(tmp_path):
    _, _, embedding, paths = build_fixture(tmp_path)
    enabled = prepare(tmp_path, paper(), embedding, paths['QUAL'])
    disabled = prepare(tmp_path, paper(), embedding, paths['QUAL'], enabled=False)
    assert enabled.review_plan == disabled.review_plan
    assert enabled.retrieval_provenance['s2'] == disabled.retrieval_provenance['s2']
    assert enabled.retrieval_provenance['memory']['context']
    assert disabled.retrieval_provenance['memory']['context'] == ''
    assert disabled.retrieval_provenance['memory']['resources']['llm_call_count'] == 0
    assert '[HUMAN MEMORY EVIDENCE RULE]' not in disabled.messages[-1]['content']
    assert 'Complete current paper' in disabled.messages[-1]['content']


def test_human_roles_are_independent_and_missing_role_has_no_memory(tmp_path):
    _, _, embedding, paths = build_fixture(tmp_path, text='Quality:\nCheck the controlled experiment.')
    assert set(paths) == set(ROLES)
    before = len(embedding.calls)
    pol = retrieve(paper(), embedding, paths['POL'], role='POL')
    assert not pol['memory_enabled'] and pol['context'] == ''
    assert pol['human_read']['provenance']['empty_reason'] == 'index_empty'
    assert len(embedding.calls) == before
    qual = retrieve(paper(), embedding, paths['QUAL'])
    assert 'controlled experiment' in qual['context']
    with pytest.raises(ValueError, match='role mismatch'):
        retrieve(paper(), embedding, paths['QUAL'], role='POL')


def test_missing_source_mode_and_legacy_snapshots_never_auto_migrate(tmp_path):
    _, _, embedding, paths = build_fixture(tmp_path)
    with pytest.raises(LegacyMemoryRemovedError, match='explicit human'):
        retrieve(paper(), embedding, paths['QUAL'], memory_runtime={})
    old = {'snapshot_protocol':'research-v2-memory-snapshot-v1','role':'QUAL','snapshot':{'state':'old'}}
    old_path = atomic_write_json(tmp_path/'old-history.json',old)
    before = old_path.read_bytes()
    with pytest.raises(LegacyMemoryRemovedError, match='human.*required'):
        validate_memory_snapshot_artifact(old)
    assert old_path.read_bytes() == before


def test_build_receipt_and_role_files_contain_no_generated_or_restorable_state(tmp_path):
    corpus, _, _, paths = build_fixture(tmp_path)
    receipt = read_json(tmp_path/'memory/build-receipt.json')
    assert receipt['generative_body_requests'] == 0
    assert receipt['coverage']['character_coverage'] == 1
    assert receipt['evidence_kind'] == 'offline_validation'
    for path in paths.values():
        snapshot = read_json(path)
        assert snapshot['source_evaluation_ids'] == []
        assert snapshot['source_review_ids'] == [s['source_id'] for s in corpus['sources']]
        assert 'snapshot' not in snapshot and '__dict__' not in snapshot
