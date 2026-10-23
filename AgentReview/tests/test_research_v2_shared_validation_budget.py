"""Human candidates cannot turn declared budgets into build capabilities.

The shared validator admits only mutations of pure ``organize`` rules. Normal
review and Mstar calls have separate capabilities; these tests do not call them.
"""
import ast

import pytest

from agentreview.research_v2.human_organization import SEED_PATH, organize_source
from agentreview.research_v2.program_validation import validate_program
from agentreview.research_v2.shared_experiment import CandidateContractError, APISharedBackend, binding
from agentreview.reviewer_runtime.toolkit import MemoryToolkit
from test_human_memory_runtime import fixture_corpus


def replace_organize(source, body):
    tree = ast.parse(source)
    method = next(node for node in ast.walk(tree)
                  if isinstance(node, ast.FunctionDef) and node.name == "organize")
    lines = source.splitlines(keepends=True)
    return "".join(lines[:method.lineno] + ["        " + line + "\n" for line in body.splitlines()]
                   + lines[method.end_lineno:])


def backend():
    value = object.__new__(APISharedBackend)
    value.human = True
    value.require_bubblewrap = False
    # A candidate cannot expand its capabilities by relying on stale budget
    # settings. The human validator never runs write/read or a generation client.
    value.generation = {"memory_build_llm_calls": 999, "memory_read_llm_calls": 999}
    return value


@pytest.mark.parametrize("seed_kind", ["human-rule-field-paragraph-v1", "evolved"])
@pytest.mark.parametrize("body", [
    'return self.toolkit.llm_completion([{ "role": "user", "content": "rewrite" }])',
    'return self.toolkit.embed([source.fields["value.review"]])',
    'return re.__dict__["__builtins__"]',
    'global hidden\nhidden = source.fields\nreturn []',
])
def test_shared_candidate_rejects_generation_state_and_reflection_capability(tmp_path, seed_kind, body):
    path = tmp_path / "candidate.py"
    path.write_text(replace_organize(SEED_PATH.read_text(), body))
    with pytest.raises(CandidateContractError, match="organize|forbidden|static|nonlocal"):
        backend()._candidate_check({"program": binding(path), "seed_kind": seed_kind})


@pytest.mark.parametrize("operation", ["read", "write"])
def test_shared_candidate_cannot_restore_old_read_or_write_extension(tmp_path, operation):
    path = tmp_path / "candidate.py"
    source = SEED_PATH.read_text()
    source += f'\n    def {operation}(self, value):\n        return "old arbitrary state"\n'
    path.write_text(source)
    with pytest.raises(CandidateContractError, match="Human-only KnowledgeBase|only KnowledgeBase.organize|frozen"):
        backend()._candidate_check({"program": binding(path), "seed_kind": "evolved"})


def test_valid_partial_organizer_runs_with_zero_model_and_embedding_calls(tmp_path, monkeypatch):
    path = tmp_path / "candidate.py"
    path.write_text(replace_organize(SEED_PATH.read_text(), '''field = source.field_order[0]
end = max(1, len(source.fields[field]) // 2)
return [{"source_id": source.source_id, "field": field, "start": 0, "end": end,
         "target_roles": ["QUAL", "CLAR"], "group": "selection", "order": 0}]'''))
    backend()._candidate_check({"program": binding(path), "seed_kind": "evolved"})
    assert validate_program(path, require_bubblewrap=False,
                            memory_runtime={"source_mode": "human"}, seed_kind="evolved") == []

    def forbidden(*args, **kwargs):
        pytest.fail("organize must never call an embedding or generation interface")

    monkeypatch.setattr(MemoryToolkit, "llm_completion", forbidden)
    monkeypatch.setattr(MemoryToolkit, "embed", forbidden)
    source = fixture_corpus("Historical human text for partial rule selection.")["sources"][0]
    first = organize_source(source, path, require_bubblewrap=False, allow_offline_fixture=True)
    second = organize_source(source, path, require_bubblewrap=False, allow_offline_fixture=True)
    assert first == second and len(first) == 1
    item = first[0]
    assert item["target_roles"] == ["QUAL", "CLAR"]
    assert item["text"] == source["fields"][item["field"]][item["start"]:item["end"]]
    assert item["end"] < len(source["fields"][item["field"]])


@pytest.mark.parametrize("runtime", [None, {}, {"source_mode": "ai"}])
def test_program_validation_never_defaults_missing_source_to_legacy(runtime):
    with pytest.raises(ValueError, match="explicit human runtime"):
        validate_program(SEED_PATH, require_bubblewrap=False, memory_runtime=runtime)
