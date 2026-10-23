"""Concurrency, durable handoff and crash recovery at the real host boundary."""
import multiprocessing
import os
import threading
import time

import pytest

from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json
from agentreview.research_v2.paper_pipeline import PaperPipeline, PipelineFailed


def test_service_capacity_cannot_be_silently_changed(tmp_path):
    from agentreview.research_v2.request_admission import Slot
    with Slot(tmp_path, 'classify', 2):
        with pytest.raises(ValueError, match='capacity'):
            Slot(tmp_path, 'classify', 4)


def test_v3_execution_profile_binds_distinct_workers_and_global_caps(tmp_path, monkeypatch):
    from agentreview.research_v2.request_admission import profile
    p = atomic_write_json(tmp_path / 'execution.json', {
        'protocol': 'shared-api-execution-v3', 'review_paper_workers': 2,
        'coco_paper_workers': 2, 'review_ready_capacity': 4, 'role_workers': 2,
        'admission_root': str(tmp_path / 'shared-service-slots'),
        'limits': {'http://127.0.0.1:14298/v1': 32, 'https://cloud/v1': 8}})
    monkeypatch.setenv('AGENTREVIEW_EXECUTION_PROFILE', str(p))
    monkeypatch.setenv('AGENTREVIEW_EXECUTION_PROFILE_SHA256', file_sha256(p))
    assert profile()['coco_paper_workers'] == 2


def test_review_handoff_releases_slot_before_scoring_and_keeps_order(tmp_path):
    first_score = threading.Event()
    third_review = threading.Event()
    def generate(pid):
        if pid == '2':
            third_review.set()
        return {'review': pid}
    def score(pid, ticket):
        first_score.set()
        if pid == '0':
            assert third_review.wait(2), 'third paper cannot wait for a scoring slot to finish'
        time.sleep(.01 if pid == '0' else .025)
        return {'paper_id': pid, 'review': ticket['review'], 'score': float(pid)}
    def verify(pid, payload):
        assert payload['review'] == pid
    def verify_result(pid, payload, value):
        assert value['paper_id'] == value['review'] == payload['review'] == pid
    flow = PaperPipeline(tmp_path, identity={'candidate': 'a'}, task_ids=list('0123456789'))
    result = flow.run(generate=generate, score=score, verify_ticket=verify, verify_result=verify_result)
    assert list(result) == list('0123456789')
    stats = read_json(tmp_path / 'progress.json')
    assert stats['ready_peak'] <= 4 and stats['score_peak'] <= 2 and stats['review_peak'] <= 2
    assert stats['score_peak'] == 2
    def forbidden(*args):
        pytest.fail('Completed cohort must not generate or score again')
    assert flow.run(generate=forbidden, score=forbidden, verify_ticket=verify,
                    verify_result=verify_result) == result
    assert read_json(tmp_path / 'progress.json')['reused_results'] == 10


def _crash_child(root):
    def generate(pid):
        return {'review': pid}
    def score(pid, payload):
        atomic_write_json(root / 'external-score.json', {'paper_id': pid, 'score': 3.14})
        os._exit(17)  # successful external receipt, before pipeline index commit
    PaperPipeline(root / 'queue', identity={'candidate': 'a'}, task_ids=['p']).run(
        generate=generate, score=score, verify_ticket=lambda *args: None,
        verify_result=lambda *args: None)


def test_process_crash_after_score_receipt_recovers_without_duplicate_call(tmp_path):
    process = multiprocessing.get_context('fork').Process(target=_crash_child, args=(tmp_path,))
    process.start(); process.join(5)
    assert process.exitcode == 17
    assert (tmp_path / 'external-score.json').exists()
    def no_generate(*args):
        pytest.fail('Durable ready review must survive a scoring crash')
    def score(pid, payload):
        # The production scorer likewise validates and reuses the receipt.
        return read_json(tmp_path / 'external-score.json')
    result = PaperPipeline(tmp_path / 'queue', identity={'candidate': 'a'}, task_ids=['p']).run(
        generate=no_generate, score=score, verify_ticket=lambda *args: None,
        verify_result=lambda pid, payload, value: value['paper_id'] == pid)
    assert result['p']['score'] == 3.14


def test_failed_score_closes_cohort_and_never_becomes_zero(tmp_path):
    def score(pid, payload):
        raise TimeoutError('incomplete Judge response')
    def run():
        return PaperPipeline(tmp_path, identity={'candidate': 'a'}, task_ids=['p']).run(
            generate=lambda pid: {'review': pid}, score=score,
            verify_ticket=lambda *args: None, verify_result=lambda *args: None)
    with pytest.raises(PipelineFailed, match='Incomplete cohort'):
        run()
    assert read_json(tmp_path / 'progress.json')['scored_papers'] == []
    with pytest.raises(PipelineFailed, match='Recorded paper failure'):
        run()


def test_changed_candidate_or_ticket_is_rejected_before_dispatch(tmp_path):
    def run(identity):
        return PaperPipeline(tmp_path, identity=identity, task_ids=['p']).run(
            generate=lambda pid: {'review': pid}, score=lambda pid, payload: {'score': 3},
            verify_ticket=lambda *args: None, verify_result=lambda *args: None)
    run({'candidate': 'a'})
    with pytest.raises(FileExistsError):
        run({'candidate': 'b'})
    ticket = next((tmp_path / 'tasks').glob('*/review-ready.json'))
    value = read_json(ticket); value['payload']['review'] = 'other-paper'
    atomic_write_json(ticket, value, immutable=False)
    with pytest.raises(ValueError, match='identity'):
        run({'candidate': 'a'})

from test_research_v2_shared_coco_integration import backend

def test_real_host_role_parallelism_fixed_meta_order_and_completed_replay(backend, monkeypatch):
    from contextlib import contextmanager
    from test_research_v2_shared_coco_integration import recipe, install_model_scores
    import test_research_v2 as fixtures
    from agentreview.research_v2 import shared_experiment as shared
    from agentreview.research_v2.constants import ROLES
    backend.execution = {'protocol':'shared-api-execution-v3','review_paper_workers':2,
                         'coco_paper_workers':2,'review_ready_capacity':4,'role_workers':2}
    barrier, lock, clients = threading.Barrier(2), threading.Lock(), []
    @contextmanager
    def client(directory):
        value = fixtures.FakeCompletion()
        with lock:
            clients.append((str(directory), value))
        yield value
    monkeypatch.setattr(backend, 'client', client)
    original = shared.run_specialist_review
    def role(**kwargs):
        if kwargs['role'] in ROLES[:2]:
            barrier.wait(timeout=10)
        return original(**kwargs)
    monkeypatch.setattr(shared, 'run_specialist_review', role)
    calls = install_model_scores(monkeypatch)
    r = recipe(backend)
    value = backend.assess(r, epoch=0)
    receipt = backend.validate(value, recipe=r, epoch=0)
    assert receipt['mean_score'] == 2.0 and calls == [(0,'final')]
    dirs = [d for d,c in clients if any(d.endswith('/'+role) for role in ROLES)]
    assert len(dirs) == len(set(dirs)) == 5
    assert len({id(c) for d,c in clients if d in dirs}) == 5
    before = len(clients)
    replay = backend.assess(r, epoch=0)
    assert replay == value and calls == [(0,'final')]
    assert [d for d,c in clients[before:] if any(d.endswith('/'+role) for role in ROLES)] == []


def _shared_slots_child(root, active, peak, lock):
    from concurrent.futures import ThreadPoolExecutor
    from agentreview.research_v2.request_admission import Slot
    def request(_):
        with Slot(root, 'shared-classify-service', 32):
            with lock:
                active.value += 1
                peak.value = max(peak.value, active.value)
            time.sleep(.04)
            with lock:
                active.value -= 1
    with ThreadPoolExecutor(max_workers=32) as pool:
        list(pool.map(request, range(64)))


def test_two_scoring_processes_share_32_slots_not_64(tmp_path):
    ctx = multiprocessing.get_context('fork')
    active, peak, lock = ctx.Value('i', 0), ctx.Value('i', 0), ctx.Lock()
    workers = [ctx.Process(target=_shared_slots_child,args=(tmp_path,active,peak,lock)) for _ in range(2)]
    for p in workers:p.start()
    for p in workers:p.join(10)
    assert all(p.exitcode == 0 for p in workers)
    assert 16 <= peak.value <= 32 and active.value == 0

def test_v3_memory_enabled_build_and_role_snapshot_restore(backend, monkeypatch):
    from contextlib import contextmanager
    import test_research_v2 as fixtures
    from test_research_v2_shared_coco_integration import recipe, install_model_scores
    from agentreview.research_v2.constants import ROLES
    backend.execution={'protocol':'shared-api-execution-v3','review_paper_workers':2,
                       'coco_paper_workers':2,'review_ready_capacity':4,'role_workers':2}
    class QueryCompletion(fixtures.FakeCompletion):
        def complete(self, messages, *, max_tokens, component, response_format=None):
            if response_format and response_format['json_schema']['name']=='Query':
                return '{"query_text":"current paper methods","reviewer_dimension":"QUAL"}'
            return super().complete(messages,max_tokens=max_tokens,component=component)
    @contextmanager
    def client(directory):
        yield QueryCompletion()
    monkeypatch.setattr(backend,'client',client)
    calls=install_model_scores(monkeypatch)
    r=recipe(backend);r['memory_enabled']=True
    result=backend.assess(r,epoch=0)
    receipt=backend.validate(result,recipe=r,epoch=0)
    assert receipt['mean_score']==2.0 and calls==[(0,'final')]
    assert len({read_json(v['path'])['snapshot_id'] for v in result['identity']['snapshots'].values()})==5
    for role in ROLES:
        snapshot=read_json(result['identity']['snapshots'][role]['path'])
        assert snapshot['role']==role
    assert backend.assess(r,epoch=0)==result and calls==[(0,'final')]
