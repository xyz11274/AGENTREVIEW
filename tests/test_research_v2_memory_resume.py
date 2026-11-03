"""Immutable human resume, not restoration of arbitrary candidate state."""
import copy
from dataclasses import dataclass
from typing import Optional

import pytest

from agentreview.reviewer_runtime.task_agent import dataclass_schema
from agentreview.research_v2.human_memory_runtime import HostReadLedger, restore_human_snapshot
from agentreview.research_v2.io import value_sha256
from test_human_memory_runtime import fixture_corpus, build, reader, FakeEmbedding


@dataclass
class MixedKnowledgeItem:
    text: str
    count: int
    ratio: float
    enabled: bool
    tags: list[str]
    note: Optional[str]


def test_shared_dataclass_schema_preserves_types_and_optional_fields():
    schema = dataclass_schema(MixedKnowledgeItem)
    assert schema['properties']['count']['type'] == 'integer'
    assert schema['properties']['ratio']['type'] == 'number'
    assert schema['properties']['enabled']['type'] == 'boolean'
    assert schema['properties']['tags']['type'] == 'array'
    assert schema['additionalProperties'] is False


def test_human_resume_uses_identical_original_and_new_candidate_identity(tmp_path):
    corpus = fixture_corpus('Exact human wording.\n尾部原文。')
    snapshot, embedding = build(corpus, vector_cache_root=tmp_path)
    calls = len(embedding.calls)
    restored = restore_human_snapshot(snapshot, corpus=corpus, allow_offline_fixture=True,
        expected_identity={'snapshot_id':snapshot['snapshot_id']})
    assert restored == snapshot
    second, _ = build(corpus, embedding=embedding, vector_cache_root=tmp_path)
    assert second == snapshot and len(embedding.calls) == calls
    with pytest.raises(ValueError, match='frozen binding'):
        restore_human_snapshot(snapshot, corpus=corpus, allow_offline_fixture=True,
            expected_identity={'snapshot_id':'another-candidate'})


def test_resume_does_not_accept_changed_corpus_or_candidate_internal_state():
    corpus = fixture_corpus()
    snapshot, _ = build(corpus)
    foreign = fixture_corpus('Other original review')
    with pytest.raises(ValueError, match='another corpus'):
        restore_human_snapshot(snapshot, corpus=foreign, allow_offline_fixture=True)
    changed = copy.deepcopy(snapshot)
    changed['items'][0]['candidate_sqlite_dump'] = 'arbitrary state'
    changed['snapshot_id'] = value_sha256({k:v for k,v in changed.items() if k != 'snapshot_id'})
    with pytest.raises(ValueError, match='hidden candidate state'):
        restore_human_snapshot(changed, corpus=corpus, allow_offline_fixture=True)


def test_embedding_failure_is_not_reported_as_successful_no_memory(tmp_path):
    corpus = fixture_corpus()
    snapshot, embedding = build(corpus)
    def fail(texts):
        raise ConnectionError('explicit offline encoding fault')
    embedding.embed = fail
    ledger = HostReadLedger(tmp_path)
    with pytest.raises(ConnectionError, match='encoding fault'):
        reader(snapshot, corpus, embedding, read_ledger=ledger).read('q')
    with pytest.raises(ValueError, match='budget consumed'):
        reader(snapshot, corpus, embedding, read_ledger=ledger).read('q')


def test_changed_embedding_identity_is_rejected_before_restored_read():
    corpus = fixture_corpus()
    snapshot, embedding = build(corpus)
    embedding.human_compute_identity['dtype'] = 'drifted'
    with pytest.raises(ValueError, match='frozen binding'):
        reader(snapshot, corpus, embedding).read('q')
