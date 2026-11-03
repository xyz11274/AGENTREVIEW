"""Human organizers cannot generate; shared review-plan failures poison RPC."""
import pytest

from agentreview.research_v2.experiment_requests import ExperimentRequestFailure
from agentreview.research_v2.failure_policy import failure_detail
from agentreview.research_v2.human_organization import HumanOrganizationError, SEED_PATH, organize_source
from agentreview.reviewer_runtime.sandbox import SandboxError, SandboxSession
from agentreview.reviewer_runtime.toolkit import MemoryToolkit
from test_human_organization import source_for


@pytest.mark.parametrize('call', ['self.toolkit.llm("rewrite")',
                                  'self.toolkit.llm_completion([])',
                                  'self.toolkit.embed(["memory"])'])
def test_organizer_cannot_hide_generation_or_embedding_requests(tmp_path, call):
    path = tmp_path / 'program.py'
    path.write_text(SEED_PATH.read_text().replace('        terms = {',
        '        try:\n            ' + call + '\n        except:\n            pass\n        terms = {'))
    with pytest.raises(HumanOrganizationError):
        organize_source(source_for({'review': 'Exact original.'}), path,
                        require_bubblewrap=True, allow_offline_fixture=True)


def test_failed_authorized_s2_call_aborts_and_poisons_sandbox():
    toolkit = MemoryToolkit(max_llm_calls_per_operation=0)
    def failed(*args, **kwargs):
        raise ExperimentRequestFailure('frozen S2 access failed')
    toolkit.retrieve_current_s2 = failed
    with SandboxSession(str(SEED_PATH), toolkit, require_bubblewrap=True) as worker:
        query = worker.program_interface().Query(query_text='test', reviewer_dimension='QUAL')
        with toolkit.paper_scope('current-paper'):
            with toolkit.operation('review_plan', max_llm_calls=0, allowed_capabilities={'retrieve_current_s2'}):
                with pytest.raises(SandboxError) as raised:
                    worker.plan_review(query, '')
        assert failure_detail(raised.value, phase='shared_candidate_run')['category'] == 'shared_runtime'
        with pytest.raises(SandboxError):
            worker.schemas()
