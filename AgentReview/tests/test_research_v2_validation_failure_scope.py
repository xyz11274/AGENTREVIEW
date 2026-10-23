"""Candidate source validation preserves infrastructure failure identity."""
import pytest
from openai import APIConnectionError
import httpx
from agentreview.research_v2 import human_organization, program_validation
from agentreview.research_v2.human_organization import SEED_PATH
from agentreview.research_v2.failure_policy import failure_detail
from agentreview.reviewer_runtime.sandbox import SandboxError


def _connection_error():
    return APIConnectionError(request=httpx.Request('POST', 'http://test.invalid/v1'))


@pytest.mark.parametrize('error_factory,category', [
    (_connection_error, 'shared_runtime'),
    (lambda: SandboxError('bubblewrap was required but this host does not permit its namespaces'), 'shared_runtime'),
    (lambda: FileNotFoundError('Frozen resource is missing'), 'shared_data'),
    (lambda: PermissionError('Read access requires restoration'), 'shared_runtime'),
    (lambda: OSError('No space left on device'), 'shared_runtime'),
])
def test_validation_preserves_shared_exception(error_factory, category, monkeypatch):
    error = error_factory()
    def unavailable(*args, **kwargs):
        raise error
    monkeypatch.setattr(human_organization, 'validate_organize_only_candidate', unavailable)
    with pytest.raises(type(error)) as raised:
        program_validation.validate_program(SEED_PATH, require_bubblewrap=True,
                                            memory_runtime={'source_mode': 'human'})
    assert raised.value is error
    assert failure_detail(error, phase='candidate_validation')['category'] == category
