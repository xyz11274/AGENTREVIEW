"""Compute identity, outage routing and byte-stable snapshot restoration."""
import copy
import json
import numpy as np
import httpx
import pytest
from agentreview.research_v2.embedding_remote import RemoteFP32Embedding
from agentreview.research_v2.io import read_json, atomic_write_json

MODEL='Qwen/Qwen3-Embedding-8B'
REV='1d8ad4ca9b3dd8059ad90a75d4983776a23d44af'

def adapter(tmp_path, monkeypatch):
    from memory_evolution.embedding_adapter import Qwen3Embedding
    monkeypatch.setattr(Qwen3Embedding, 'audit_token_lengths', lambda self,texts:
        {'max_token_count_before_truncation':2000 if 'long' in texts else 10})
    obj=RemoteFP32Embedding(model=MODEL,revision=REV,cache_path=tmp_path/'cache.sqlite',
        service={'identity':{'model_id':MODEL,'model_revision':REV,'compute_dtype':'float32','batch_size':1},
                 'max_tokens':1843,'url':'http://unused','timeout_seconds':1})
    return obj

def vector(index):
    result=np.zeros(4096,dtype=np.float32); result[index]=1
    return result.tolist()

def test_outage_only_routes_new_text_and_preserves_prior_gpu_vector(tmp_path,monkeypatch):
    a=adapter(tmp_path,monkeypatch)
    monkeypatch.setattr(a,'_gpu',lambda text:vector(0))
    original=a(['old'])
    def unavailable(text):raise httpx.ConnectError('offline')
    monkeypatch.setattr(a,'_gpu',unavailable)
    monkeypatch.setattr(a,'_cpu',lambda text:vector(1))
    assert a(['old','new']) == original+[vector(1)]
    records=[read_json(p) for p in (a.root/'routes').glob('*.json')]
    assert {r['lane'] for r in records} == {'cpu','gpu'}
    assert len({r['lane_fingerprint'] for r in records}) == 2
    b=adapter(tmp_path,monkeypatch)
    monkeypatch.setattr(b,'_gpu',lambda text:pytest.fail('recovery must use exact cache'))
    monkeypatch.setattr(b,'_cpu',lambda text:pytest.fail('no recomputation during restore'))
    assert np.array_equal(np.asarray(b(['old'])),np.asarray(original))
    a.close();b.close()

def test_long_input_goes_cpu_without_silent_gpu_truncation(tmp_path,monkeypatch):
    a=adapter(tmp_path,monkeypatch)
    monkeypatch.setattr(a,'_gpu',lambda text:pytest.fail('long input cannot reach GPU'))
    monkeypatch.setattr(a,'_cpu',lambda text:vector(1))
    assert a(['long']) == [vector(1)]
    assert read_json(next((a.root/'routes').glob('*.json')))['reason']=='outside-tested-gpu-envelope'
    a.close()

def test_corrupt_cached_vector_and_changed_model_fail_closed(tmp_path,monkeypatch):
    a=adapter(tmp_path,monkeypatch)
    monkeypatch.setattr(a,'_gpu',lambda text:vector(0))
    a(['old'])
    p=next((a.root/'routes').glob('*.json'));v=read_json(p);v['vector']=vector(1)
    atomic_write_json(p,v,immutable=False)
    monkeypatch.setattr(a,'_cpu',lambda text:pytest.fail('corruption cannot trigger CPU fallback'))
    with pytest.raises(ValueError,match='cache'):a(['old'])
    a.http.close()
    a.http=httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={'fingerprint':'wrong','status':'ready'})),base_url='http://unused')
    monkeypatch.setattr(a,'_gpu',RemoteFP32Embedding._gpu.__get__(a))
    with pytest.raises(ValueError,match='identity changed'):a(['new'])
    a.close()
