"""Program validation and recovery regression scenarios; no model requests."""
from pathlib import Path

import pytest

from agentreview.research_v2 import program_validation as validation
from agentreview.research_v2.io import read_json
from agentreview.research_v2.memory import seed_program_path
from agentreview.research_v2.program_patch import extract_program
from test_mstar_adapter import RecordedClient, runner


@pytest.mark.parametrize('statement', [
    'self.state.append(source.source_id)',
    'source.provenance["path"]',
])
def test_validation_rejects_hidden_state_and_metadata_access(tmp_path, statement):
    source = seed_program_path('human-rule-field-paragraph-v1').read_text().replace(
        '        terms = {', '        ' + statement + '\n        terms = {')
    path = tmp_path / 'program.py'
    path.write_text(source)
    errors = validation.validate_program(path, require_bubblewrap=True,
                                        memory_runtime={'source_mode': 'human'})
    assert errors and any('pure-rule' in error or 'nonlocal' in error or 'source' in error for error in errors)


def test_unapplicable_patch_has_actionable_error_instead_of_empty_string():
    source = seed_program_path('human-rule-field-paragraph-v1').read_text()
    response = '*** Begin Patch\n*** Update File: program.py\n@@ imaginary context\n-missing\n+new\n*** End Patch'
    with pytest.raises(ValueError, match='operation 1.*program.py'):
        extract_program(source, response)


def test_runtime_repair_can_correct_a_malformed_first_response(tmp_path):
    source = seed_program_path('human-rule-field-paragraph-v1').read_text()
    client = RecordedClient('No usable patch.', '```python\n' + source + '\n```')
    adapter = runner(tmp_path, client)
    code, _ = adapter.run(code=source, prompt='repair', iteration=1, score=0,
                          violation='organization span exceeded the admitted field')
    assert code.strip() == source.strip()
    trace = read_json(tmp_path / 'mstar-trace.json')
    assert trace['protocol'] == 'mstar-program-evolution-v4'
    assert len(trace['calls']) == 2




