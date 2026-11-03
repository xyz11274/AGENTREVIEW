"""Negative host-boundary tests; encoders/tokenizers are offline fixtures."""
import copy
from concurrent.futures import ThreadPoolExecutor
import os

import pytest

from agentreview.research_v2 import human_memory_runtime as runtime
from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256
from test_human_memory_runtime import fixture_corpus, build, reader, item, FakeEmbedding


def test_self_hashed_cache_forgery_does_not_become_a_cache_hit(tmp_path):
    corpus = fixture_corpus()
    _, embedding = build(corpus, vector_cache_root=tmp_path)
    cache_file = next(tmp_path.glob('*.json'))
    bad = read_json(cache_file)
    bad['vector'] = [0.0, 1.0, 0.0, 0.0]
    bad['vector_sha256'] = value_sha256(bad['vector'])
    atomic_write_json(cache_file, bad, immutable=False)
    with pytest.raises(ValueError, match='authentication|untrusted'):
        build(corpus, embedding=embedding, vector_cache_root=tmp_path)


def test_snapshot_item_ids_are_recomputed_not_trusted():
    corpus = fixture_corpus()
    snapshot, _ = build(corpus)
    snapshot['items'][0]['item_id'] = 'forged'
    snapshot['roles']['QUAL'] = ['forged']
    snapshot['binding']['organization_plan_hash'] = value_sha256([
        {k:v for k,v in row.items() if k not in {'vector','content_tokens'}} for row in snapshot['items']])
    snapshot['snapshot_id'] = value_sha256({k:v for k,v in snapshot.items() if k != 'snapshot_id'})
    with pytest.raises(ValueError, match='item identity'):
        runtime.restore_human_snapshot(snapshot, corpus=corpus, allow_offline_fixture=True)


def test_reader_rebuilt_session_replays_same_read_without_new_embedding(tmp_path):
    corpus = fixture_corpus('a'*1000)
    snapshot, embedding = build(corpus)
    ledger = runtime.HostReadLedger(tmp_path)
    first = reader(snapshot, corpus, embedding, read_ledger=ledger).read('frozen query')
    calls = len(embedding.calls)
    # Restoring a host ledger is authenticated, not a fresh query allowance.
    second = reader(snapshot, corpus, embedding, read_ledger=runtime.HostReadLedger(tmp_path)).read('frozen query')
    assert first['text'] == second['text'] and len(embedding.calls) == calls
    with pytest.raises(ValueError, match='budget consumed'):
        reader(snapshot, corpus, embedding, read_ledger=ledger).read('scan another part')


def test_incomplete_or_failed_query_cannot_reset_scope_budget():
    corpus = fixture_corpus()
    snapshot, embedding = build(corpus)
    ledger = runtime.HostReadLedger()
    reader(snapshot, corpus, embedding, read_ledger=ledger).query('q')
    with pytest.raises(ValueError, match='budget consumed'):
        reader(snapshot, corpus, embedding, read_ledger=ledger).read('q')


def test_cache_refuses_symlink_root_record_and_lock(tmp_path):
    corpus = fixture_corpus()
    real = tmp_path/'real'; real.mkdir(mode=0o700)
    link = tmp_path/'link'; link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match='non-symlink'):
        build(corpus, vector_cache_root=link)
    _, embedding = build(corpus, vector_cache_root=real)
    path = next(real.glob('*.json'))
    destination = tmp_path/'outside'; destination.write_text(path.read_text())
    path.unlink(); path.symlink_to(destination)
    with pytest.raises((ValueError, OSError)):
        build(corpus, embedding=embedding, vector_cache_root=real)
    assert destination.read_text()


def test_parallel_cache_encode_publishes_exactly_once(tmp_path):
    embedding = FakeEmbedding()
    identity = {'compute_identity':embedding.human_compute_identity}
    def work(_):
        return runtime.ImmutableHumanVectors(embedding, identity, tmp_path).encode('exact input')
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(work, range(16)))
    assert len(embedding.calls) == 1 and all(r == results[0] for r in results)


def test_vector_overflow_is_not_valid_cosine_input():
    with pytest.raises(ValueError, match='positive norm'):
        runtime._vector([1e308, 1e308])


def test_tool_expansion_cannot_expose_more_than_total_memory_budget():
    corpus = fixture_corpus('a'*2600)
    snapshot, embedding = build(corpus)
    current = reader(snapshot, corpus, embedding)
    hit = current.query('query')[0]
    expansion = current.expand_hit(hit['handle'])
    assert len(runtime.render_fragments([expansion]) if expansion['text'] else '') <= 2048
    result = reader(snapshot, corpus, embedding).read('query')
    assert result['text'] == '' and result['provenance']['empty_reason'] == 'budget_zero'


@pytest.mark.parametrize('changed_scope', ['role', 'candidate', 'paper'])
def test_handles_cannot_cross_any_host_scope(changed_scope):
    corpus = fixture_corpus()
    from test_human_memory_runtime import item
    snapshot, embedding = build(corpus, [item(corpus, roles=['QUAL','POL'])])
    one = reader(snapshot, corpus, embedding)
    hit = one.query('query')[0]
    if changed_scope == 'candidate':
        other_snapshot, _ = build(corpus, [item(corpus, 1, roles=['QUAL','POL'])], embedding=embedding)
        two = reader(other_snapshot, corpus, embedding)
    elif changed_scope == 'role':
        two = reader(snapshot, corpus, embedding, role='POL')
    else:
        two = runtime.HumanMemoryReader(snapshot=snapshot, corpus=corpus, role='QUAL',
            current_paper_id='another-paper', embedding_client=embedding,
            embedding_identity={'compute_identity':embedding.human_compute_identity},
            token_counter=len, allow_offline_fixture=True)
    with pytest.raises(ValueError, match='cross-scope'):
        two.expand_hit(hit['handle'])


def test_tampered_or_interrupted_read_ledger_is_a_failure(tmp_path):
    corpus = fixture_corpus()
    snapshot, embedding = build(corpus)
    ledger = runtime.HostReadLedger(tmp_path)
    reader(snapshot, corpus, embedding, read_ledger=ledger).read('query')
    record = next(tmp_path.glob('*.json'))
    value = read_json(record); value['result']['text'] = 'forged reference'
    atomic_write_json(record, value, immutable=False)
    with pytest.raises(ValueError, match='authentication'):
        reader(snapshot, corpus, embedding, read_ledger=runtime.HostReadLedger(tmp_path)).read('query')


def test_interrupted_cache_publication_never_publishes_partial_vector(tmp_path, monkeypatch):
    embedding = FakeEmbedding()
    cache = runtime.ImmutableHumanVectors(embedding, {'compute_identity':embedding.human_compute_identity}, tmp_path)
    original = cache._store.write
    def fail(*args, **kwargs):
        raise OSError('explicit offline fault injection before cache publication')
    monkeypatch.setattr(cache._store, 'write', fail)
    with pytest.raises(OSError, match='fault injection'):
        cache.encode('input')
    assert not list(tmp_path.glob('*.json'))
    monkeypatch.setattr(cache._store, 'write', original)
    assert cache.encode('input') == [1.0,0.0,0.0,0.0]


def test_signed_ledger_record_cannot_be_relocated_between_role_scopes(tmp_path):
    from test_human_memory_runtime import item
    corpus = fixture_corpus()
    snapshot, embedding = build(corpus, [item(corpus, roles=['QUAL','POL'])])
    ledger = runtime.HostReadLedger(tmp_path)
    qual = reader(snapshot, corpus, embedding, read_ledger=ledger)
    qual.read('same')
    pol = reader(snapshot, corpus, embedding, role='POL', read_ledger=ledger)
    pol.read('same')
    (tmp_path/(qual._scope+'.json')).write_bytes((tmp_path/(pol._scope+'.json')).read_bytes())
    with pytest.raises(ValueError, match='scope'):
        reader(snapshot, corpus, embedding, read_ledger=ledger).read('same')


def test_unsafe_host_store_permissions_and_fifo_records_fail_closed(tmp_path):
    unsafe = tmp_path/'unsafe'; unsafe.mkdir(); unsafe.chmod(0o777)
    embedding = FakeEmbedding()
    with pytest.raises(ValueError, match='not group/world writable'):
        runtime.ImmutableHumanVectors(embedding, {'compute_identity':embedding.human_compute_identity}, unsafe)
    root = tmp_path/'safe'
    cache = runtime.ImmutableHumanVectors(embedding, {'compute_identity':embedding.human_compute_identity}, root)
    cache.encode('input')
    record = next(root.glob('*.json')); record.unlink(); os.mkfifo(record)
    with pytest.raises(ValueError, match='regular file'):
        cache.encode('input')


def test_runtime_identities_never_persist_credential_fields(tmp_path):
    corpus = fixture_corpus()
    embedding = FakeEmbedding()
    with pytest.raises(ValueError, match='Credential fields'):
        runtime.materialize_human_snapshot(corpus=corpus,
            items=[item(corpus)],
            program_identity={'program_sha256':'p'*64}, embedding_client=embedding,
            embedding_identity={'compute_identity':embedding.human_compute_identity,
                                'api_key':'explicit-offline-secret-sentinel'},
            token_counter=len, tokenizer_identity={'method':'offline-fixture'},
            output_path=tmp_path/'bundle.json',allow_offline_fixture=True)
    assert not list(tmp_path.glob('*.json')) and not embedding.calls
