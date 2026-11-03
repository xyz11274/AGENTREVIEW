"""Fixed human review plan, current-paper S2 and exact materialization recovery."""
import copy
import json
from unittest.mock import patch

import pytest

from agentreview.research_v2.human_organization import SEED_PATH, validate_organize_only_candidate
from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256
from agentreview.research_v2.models import Paper
from agentreview.research_v2.review import run_specialist_review
from test_human_memory_adapter import build_fixture, runtime, NoCompletion


class FakeCompletion:
    def __init__(self, error=None):
        self.error, self.calls = error, []
    def complete(self, messages, *, max_tokens, component, response_format=None):
        self.calls.append(component)
        if self.error is not None: raise self.error
        return 'explicit offline prepared Specialist Review'


@pytest.fixture
def prepared_case(tmp_path):
    _, _, embedding, paths = build_fixture(tmp_path)
    paper_path = atomic_write_json(tmp_path/'paper.json', Paper('p1','Current Test Paper',
        'Robust evaluation.', '# Current Test Paper\nMethod and results.').to_dict())
    s2_path = tmp_path/'s2.jsonl'
    rows = [{'paper_id':'p1','pool_version':'offline-s2-v1','retrieved_papers':[
        {'paperId':'s1','title':'Current Related Evidence','abstract':'Relevant frozen abstract.'}]},
        {'paper_id':'other','pool_version':'offline-s2-v1','retrieved_papers':[
        {'paperId':'foreign','title':'FOREIGN_PAPER_MUST_NOT_REACH_PROMPT','abstract':'Other-paper evidence.'}]}]
    s2_path.write_text('\n'.join(json.dumps(r) for r in rows)+'\n')
    def review(run_id='offline-run',client=None,**kwargs):
        arguments = dict(paper_path=paper_path,role='QUAL',program_path=SEED_PATH,
            snapshot_path=paths['QUAL'],run_id=run_id,output_root=tmp_path,
            completion_client=client or FakeCompletion(), model_identity={'model':'explicit-offline-reviewer','offline_fixture':True},
            program_version='offline-human-seed', frozen_s2_path=s2_path,
            embedding_client=embedding,embedding_identity={'compute_identity':embedding.human_compute_identity},
            require_bubblewrap=False,memory_runtime=runtime(),max_tokens=4096)
        return run_specialist_review(**{**arguments,**kwargs})
    return review, paper_path, s2_path, paths


@pytest.mark.parametrize('replacement',[
    ('evidence = toolkit.retrieve_current_s2(limit=5)','evidence = []'),
    ('"selected_s2_ids": selected_ids,','"selected_s2_ids": selected_ids + ["forged-id"],'),
])
def test_modifying_frozen_plan_is_rejected_instead_of_evolving_s2_policy(tmp_path,replacement):
    old,new = replacement
    source = SEED_PATH.read_text()
    assert old in source
    candidate = tmp_path/'changed-policy.py';candidate.write_text(source.replace(old,new,1))
    with pytest.raises(ValueError,match='organize|frozen'):
        validate_organize_only_candidate(candidate)


def test_only_current_paper_frozen_s2_and_fixed_plan_reach_prompt(prepared_case,tmp_path):
    review,_,_,_ = prepared_case
    value = review()
    request = read_json(tmp_path/'reviews/offline-run/p1/QUAL.request.json')
    prompt = request['messages'][1]['content']
    assert 'Current Related Evidence' in prompt and 'FOREIGN_PAPER_MUST_NOT_REACH_PROMPT' not in prompt
    assert value['retrieval_provenance']['s2']['selected_ids'] == ['s1']
    assert value['retrieval_provenance']['s2']['lookup_count'] == 1


def test_exact_materialized_request_resumes_without_reexecuting_organizer(prepared_case,tmp_path):
    review,_,_,_ = prepared_case
    first = review()
    request_path = tmp_path/'reviews/offline-run/p1/QUAL.request.json'
    before = request_path.read_bytes()
    client = FakeCompletion(AssertionError('must not call model again'))
    with patch('agentreview.research_v2.review.prepare_review_invocation',
               side_effect=AssertionError('must not prepare again')):
        resumed = review(client=client)
    assert resumed['review_id'] == first['review_id'] and not client.calls
    assert request_path.read_bytes() == before
    with pytest.raises(ValueError,match='input identity mismatch'):
        review(embedding_identity={'provider':'changed'})


def test_request_rejects_s2_or_prompt_drift_without_generating(prepared_case,tmp_path):
    review,_,s2_path,_ = prepared_case
    review()
    s2_path.write_text(s2_path.read_text()+'\n')
    client = FakeCompletion()
    with pytest.raises(ValueError,match='input identity mismatch'):
        review(client=client)
    assert not client.calls
    review(run_id='tamper-run')
    path = tmp_path/'reviews/tamper-run/p1/QUAL.request.json'
    value = read_json(path);value['messages'][1]['content'] += '\ntamper'
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='materialization hash mismatch'):
        review(run_id='tamper-run',client=client)
    assert not client.calls


def test_legacy_request_bubblewrap_compatibility_is_rejected(prepared_case,tmp_path):
    review,_,_,_ = prepared_case
    review()
    path = tmp_path/'reviews/offline-run/p1/QUAL.request.json'
    value = read_json(path);value['input_identity'].pop('require_bubblewrap')
    value['preparation_sha256'] = value_sha256({k:v for k,v in value.items() if k != 'preparation_sha256'})
    path.write_text(json.dumps(value))
    before = path.read_bytes(); client=FakeCompletion()
    with pytest.raises(ValueError,match='input identity mismatch'):
        review(client=client)
    with pytest.raises(ValueError,match='legacy|Legacy|removed'):
        review(client=client,_allow_legacy_missing_require_bubblewrap=True)
    assert path.read_bytes() == before and not client.calls
