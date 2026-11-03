from pathlib import Path
import pytest

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.io import read_json
from agentreview.research_v2.memory import seed_program_path
from agentreview.research_v2.mstar_adapter import MstarReflection, ReflectionFailure, source_identity


RUNTIME = {"source_mode": "human"}


class RecordedClient:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def complete(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        assert "response_format" not in kwargs
        return next(self.responses)


def patch(old, new):
    return ("*** Commit Message\nUse grounded memory.\n\n*** Begin Patch\n*** Update File: program.py\n@@\n-"
            + old + "\n+" + new + "\n*** End Patch\n")


def runner(tmp_path, client):
    return MstarReflection(client=client, model=ModelConfig(), runtime=RUNTIME, directory=tmp_path)


def test_native_organize_patch_applies_and_passes_host_validation(tmp_path):
    source = seed_program_path("human-rule-field-paragraph-v1").read_text()
    line = next(x for x in source.splitlines() if '"group": "paragraph"' in x)
    modified = line.replace('"paragraph"', '"segment"')
    client = RecordedClient(patch(line, modified))
    adapter = runner(tmp_path, client)
    code, change = adapter.run(code=source, prompt=adapter.prompt(source, 4, 1), iteration=1, score=4)
    assert code == source.replace(line, modified)
    assert change == "Use grounded memory."
    assert client.requests[0][1]["max_tokens"] == ModelConfig().max_output_tokens
    assert read_json(tmp_path / "mstar-trace.json")["events"][-1]["error"] is None
    assert source_identity()


def test_upstream_full_code_fallback_is_retained(tmp_path):
    source = seed_program_path("human-rule-field-paragraph-v1").read_text()
    adapter = runner(tmp_path, RecordedClient("```python\n" + source + "\n```"))
    code, _ = adapter.run(code=source, prompt="reflect", iteration=1, score=4)
    assert code.strip() == source.strip()


def test_unknown_api_is_repaired_using_native_error_feedback(tmp_path):
    source = seed_program_path("human-rule-field-paragraph-v1").read_text()
    old = "        self.toolkit = toolkit"
    first = "*** Begin Patch\n*** Update File: program.py\n@@\n " + old + "\n+        self.config = toolkit.memory_runtime\n*** End Patch\n"
    fix = "*** Begin Patch\n*** Update File: program.py\n@@\n " + old + "\n-        self.config = toolkit.memory_runtime\n*** End Patch\n"
    client = RecordedClient(first, fix)
    adapter = runner(tmp_path, client)
    code, _ = adapter.run(code=source, prompt="reflect", iteration=1, score=4)
    assert code == source
    assert len(client.requests) == 2
    prompt = client.requests[1][0][-1]["content"]
    assert "Unknown toolkit interface: memory_runtime" in prompt
    assert "HUMAN ORGANIZE-ONLY CONTRACT" in prompt and "No toolkit calls" in prompt
    assert "3000" not in prompt


def test_native_format_failure_gets_three_repairs_and_persists_all_responses(tmp_path):
    source = seed_program_path("human-rule-field-paragraph-v1").read_text()
    client = RecordedClient(*["No patch here."] * 4)
    adapter = runner(tmp_path, client)
    with pytest.raises(ReflectionFailure):
        adapter.run(code=source, prompt="reflect", iteration=1, score=4)
    trace = read_json(tmp_path / "mstar-trace.json")
    assert trace["max_fix_attempts"] == 3 and len(trace["calls"]) == 4
    assert all(Path(call["path"]).read_text() == "No patch here." for call in trace["calls"])


def test_plain_json_source_is_not_a_supported_reflection_protocol(tmp_path):
    client = RecordedClient(*['{"program":"pass", "change":"invented protocol"}'] * 4)
    adapter = runner(tmp_path, client)
    with pytest.raises(ReflectionFailure):
        adapter.run(code=seed_program_path("human-rule-field-paragraph-v1").read_text(), prompt="reflect", iteration=1, score=4)


def test_repeated_file_updates_apply_in_order_in_one_request(tmp_path):
    source = seed_program_path("human-rule-field-paragraph-v1").read_text()
    first = "                for offset in range(start, end, 1024):"
    second = "                    cuts.append([offset, min(offset + 1024, end)])"
    patch_body = ("*** Begin Patch\n*** Update File: program.py\n@@\n-" + first
        + '\n+' + first.replace('1024', '512')
        + "\n*** Update File: program.py\n@@\n-" + second
        + '\n+' + second.replace('1024', '512') + '\n*** End Patch\n')
    client = RecordedClient(patch_body)
    adapter = runner(tmp_path, client)
    result, _ = adapter.run(code=source, prompt="reflect", iteration=1, score=4)
    assert result == source.replace(first, first.replace('1024', '512')).replace(second, second.replace('1024', '512'))
    assert len(client.requests) == 1


def test_validation_rejects_noncanonical_source_and_frozen_reader_changes(tmp_path):
    from agentreview.research_v2.program_validation import validate_program
    source = seed_program_path("human-rule-field-paragraph-v1").read_text()
    path = tmp_path / "invalid_source.py"
    path.write_text(source.replace("text = source.fields[field]", "text = source.provenance"))
    errors = validate_program(path, require_bubblewrap=True, memory_runtime=RUNTIME, seed_kind="evolved")
    assert errors and any("source" in error for error in errors)
    path.write_text(source.replace('ALWAYS_ON_KNOWLEDGE = ', 'ALWAYS_ON_KNOWLEDGE = "Changed" + '))
    errors = validate_program(path, require_bubblewrap=True, memory_runtime=RUNTIME, seed_kind="evolved")
    assert any('only KnowledgeBase.organize' in error for error in errors)
