"""Removed build modes must fail before data/model access, with no migration."""
import pytest

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.experiment_protocol import load_experiment_protocol, pending_experiment_template
from agentreview.research_v2.io import atomic_write_json
from agentreview.research_v2.memory import seed_program_path, validate_memory_snapshot_artifact


@pytest.mark.parametrize("source", [None, {}, {"mode": "ai"}, {"mode": "legacy"}])
def test_missing_or_legacy_source_rejected_before_other_assets(tmp_path, source):
    document = {"protocol": "shared-memory-experiment-v1", "status": "frozen",
                "experiment_id": "offline-rejection-test", "model": ModelConfig().protocol_config()}
    if source is not None:
        document["memory_source"] = source
    path = atomic_write_json(tmp_path / "experiment.json", document)
    with pytest.raises(ValueError, match="explicit human"):
        load_experiment_protocol(path)


@pytest.mark.parametrize("seed", ["vector_search", "llm_summarizer", "experience_learner", "no_memory"])
def test_legacy_seed_registration_is_removed(seed):
    with pytest.raises(ValueError, match="removed"):
        seed_program_path(seed)


def test_legacy_snapshot_is_explicitly_rejected():
    with pytest.raises(ValueError, match="human.*required|old.*removed"):
        validate_memory_snapshot_artifact({"snapshot_protocol": "research-v2-memory-snapshot-v1"})


def test_default_pending_template_is_explicit_human():
    assert pending_experiment_template()["memory_source"]["mode"] == "human"
