"""Human programs never restore arbitrary candidate state; old build APIs reject."""
import pytest

from agentreview.research_v2 import program_validation as validation
from agentreview.research_v2.human_organization import SEED_ID, SEED_PATH
from agentreview.research_v2.memory import seed_program_path
from agentreview.reviewer_runtime.sandbox import SandboxError, SandboxSession
from agentreview.reviewer_runtime.toolkit import MemoryToolkit


@pytest.mark.parametrize('seed', ['vector_search', 'llm_summarizer', 'experience_learner', 'no_memory'])
def test_old_seed_registration_is_explicitly_rejected(seed):
    with pytest.raises(ValueError, match='human|removed|Unknown'):
        seed_program_path(seed)


def test_human_validation_does_not_restore_candidate_internal_state(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('candidate-state RPC must never be used')
    monkeypatch.setattr(SandboxSession, 'restore', forbidden)
    monkeypatch.setattr(SandboxSession, 'snapshot', forbidden)
    assert validation.validate_program(SEED_PATH, require_bubblewrap=True,
        memory_runtime={'source_mode': 'human'}, seed_kind=SEED_ID) == []
    path = tmp_path / 'stateful.py'
    path.write_text(SEED_PATH.read_text().replace('self.toolkit = toolkit', 'self.toolkit = toolkit\n        self.state = []'))
    assert validation.validate_program(path, require_bubblewrap=True,
        memory_runtime={'source_mode': 'human'}, seed_kind='evolved')


def test_arbitrary_state_and_sql_payloads_cannot_enter_worker():
    toolkit = MemoryToolkit(max_llm_calls_per_operation=0)
    with SandboxSession(str(SEED_PATH), toolkit, require_bubblewrap=True) as worker:
        with pytest.raises(SandboxError, match='disabled'):
            worker.restore({'knowledge_base_state': {'bad': 'state'}, 'sqlite_dump': ['ATTACH DATABASE']})
        with pytest.raises(SandboxError, match='disabled'):
            worker.snapshot()
        assert worker.program_interface().Query('offline', 'QUAL').query_text == 'offline'


def test_legacy_build_configuration_cannot_request_old_validation():
    with pytest.raises(ValueError, match='explicit human'):
        validation.validate_program(SEED_PATH, require_bubblewrap=True,
                                    memory_runtime={'build_llm_calls': 2})
