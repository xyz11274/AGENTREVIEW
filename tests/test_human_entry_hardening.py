"""Final host gates use external evidence, never a self-reported ready flag."""
import copy

import pytest

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.human_token_admission import validate_token_admission
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, safe_component
from agentreview.research_v2.memory import validate_memory_snapshot_artifact


def ref(path):
    return {"path":str(path), "sha256":file_sha256(path)}


@pytest.mark.parametrize("value", ["../escape", "..", "a/b", "a\\b", "x\x00y", "", " leading"])
def test_ids_never_become_output_paths(value):
    with pytest.raises(ValueError,match="single path component"):
        safe_component(value)


@pytest.mark.parametrize("protocol", ["human-role-memory-v1", "research-v2-memory-snapshot-v1"])
def test_all_pre_hardening_snapshots_are_rejected_without_migration(protocol):
    with pytest.raises(ValueError,match="old snapshots removed"):
        validate_memory_snapshot_artifact({"snapshot_protocol":protocol})


def calibration(tmp_path):
    from types import SimpleNamespace
    from human_source_test_support import install_token_calibration_fixture
    f=SimpleNamespace(root=tmp_path,config={"model":ModelConfig().protocol_config()},ref=ref)
    install_token_calibration_fixture(f)
    return f.config['token_accounting_admission']


def test_token_gate_recomputes_api_usage_even_after_self_hash_is_updated(tmp_path):
    external=calibration(tmp_path)
    assert validate_token_admission(external,ModelConfig())['case_count']==3
    report=read_json(external['path'])
    response_ref=report['cases'][0]['response']
    response=read_json(response_ref['path']);response['usage']['prompt_tokens']+=1
    atomic_write_json(response_ref['path'],response,immutable=False)
    response_ref['sha256']=file_sha256(response_ref['path'])
    atomic_write_json(external['path'],report,immutable=False)
    with pytest.raises(ValueError,match='API usage'):
        validate_token_admission(ref(external['path']),ModelConfig())


def test_token_gate_rejects_fixture_or_incomplete_calibration(tmp_path):
    external=calibration(tmp_path); original=read_json(external['path'])
    for mutate in (lambda r:r.update(test_only=True),lambda r:r.update(cases=r['cases'][:1]),
                   lambda r:r.update(encoder_identity={"method":"estimated"})):
        report=copy.deepcopy(original);mutate(report)
        atomic_write_json(external['path'],report,immutable=False)
        with pytest.raises(ValueError):
            validate_token_admission(ref(external['path']),ModelConfig())
