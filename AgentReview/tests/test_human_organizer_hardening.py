"""Offline attacks against the host/worker organizer boundary; no model calls."""
import time
from pathlib import Path

import pytest

from agentreview.research_v2.human_organization import (
    HumanOrganizationError, SEED_PATH, organize_source, validate_organize_only_candidate,
)
from agentreview.reviewer_runtime.sandbox import SandboxError, SandboxSession
from agentreview.reviewer_runtime.toolkit import MemoryToolkit
from test_human_organization import source_for


def changed(tmp_path, prefix):
    path = tmp_path / 'candidate.py'
    path.write_text(SEED_PATH.read_text().replace('        terms = {', prefix + '\n        terms = {'))
    return path


@pytest.mark.parametrize('attack', [
    '        KnowledgeBase.read = lambda *args: "changed"',
    '        re.secret = source.fields',
    '        leaked = dataclass.__globals__',
    '        leaked = __builtins__["open"]',
    '        leaked = source.original_message',
    '        leaked = source.provenance',
    '        leaked = self.toolkit',
    '        leaked = "{0.__class__}".format(source)',
    '        import re as alias',
    '        def nested():\n            return source.source_id',
])
def test_organize_rejects_nonlocal_access_and_mutation(tmp_path, attack):
    with pytest.raises(HumanOrganizationError):
        validate_organize_only_candidate(changed(tmp_path, attack))


def test_real_worker_receives_only_minimal_source(tmp_path, monkeypatch):
    source = source_for({'review': 'Exact human original.'})
    seen = []
    original = SandboxSession.organize

    def observed(self, value):
        seen.append(value)
        return original(self, value)

    monkeypatch.setattr(SandboxSession, 'organize', observed)
    organize_source(source, allow_offline_fixture=True, require_bubblewrap=True)
    assert seen and all(set(value) == {'source_id', 'field_order', 'fields'} for value in seen)


@pytest.mark.parametrize('command', ['write', 'read', 'snapshot', 'restore'])
def test_real_worker_rejects_legacy_state_commands(command):
    toolkit = MemoryToolkit(max_llm_calls_per_operation=0)
    with SandboxSession(str(SEED_PATH), toolkit, require_bubblewrap=True) as worker:
        with pytest.raises(SandboxError, match='legacy|unsupported|disabled'):
            worker._command(command, snapshot={'sqlite_dump': ['ATTACH DATABASE']})


def test_infinite_loop_is_killed_with_bounded_wall_time(tmp_path):
    source = source_for({'review': 'Exact human original.'})
    path = changed(tmp_path, '        while True:\n            pass')
    started = time.monotonic()
    with pytest.raises((SandboxError, TimeoutError)):
        organize_source(source, path, allow_offline_fixture=True,
                        require_bubblewrap=True, timeout_seconds=1)
    assert time.monotonic() - started < 5


def test_span_output_count_is_bounded_before_host_materialization(tmp_path):
    source = source_for({'review': 'Exact human original.'})
    path = changed(tmp_path, '        return [{}] * 10001')
    with pytest.raises(SandboxError, match='bounded|10000'):
        organize_source(source, path, allow_offline_fixture=True, require_bubblewrap=True)


def test_memory_exhaustion_is_failure_not_partial_organization(tmp_path):
    source = source_for({'review': 'Exact human original.'})
    path = changed(tmp_path, '        result = [0] * 100000000')
    with pytest.raises(SandboxError, match='MemoryError|exited unexpectedly'):
        organize_source(source, path, allow_offline_fixture=True, require_bubblewrap=True)


def test_worker_rejects_excess_source_metadata_even_for_valid_program():
    toolkit = MemoryToolkit(max_llm_calls_per_operation=0)
    source = source_for({'review': 'Exact original.'})
    with SandboxSession(str(SEED_PATH), toolkit, require_bubblewrap=True) as worker:
        with pytest.raises(SandboxError, match='only source_id'):
            worker.organize(source)


def test_frozen_review_plan_keeps_authorized_s2_capability_without_models():
    pool = [{'paperId': 's2-example', 'title': 'Frozen related work'}]
    toolkit = MemoryToolkit(max_llm_calls_per_operation=0, s2_retrieval_pool={'new-paper': pool})
    with SandboxSession(str(SEED_PATH), toolkit, require_bubblewrap=True) as worker:
        program = worker.program_interface()
        with toolkit.paper_scope('new-paper'):
            with toolkit.operation('review_plan', max_llm_calls=0, allowed_capabilities={'retrieve_current_s2'}):
                result = worker.plan_review(program.Query('query', 'QUAL'), 'Historical reference data')
    assert result['selected_s2_ids'] == ['s2-example']
    assert result['s2_disposition'] == 'use'


def test_wall_memory_and_cpu_limits_cannot_be_disabled():
    toolkit = MemoryToolkit(max_llm_calls_per_operation=0)
    for options in ({'timeout_seconds': float('inf')}, {'timeout_seconds': 0},
                    {'memory_mb': 0}, {'memory_mb': 1000000}, {'cpu_seconds': 0}):
        with pytest.raises(ValueError):
            SandboxSession(str(SEED_PATH), toolkit, **options)


def test_source_and_baseline_limits_are_explicit(tmp_path):
    path = tmp_path / 'candidate.py'
    path.write_text(' ' * 262145)
    with pytest.raises(HumanOrganizationError, match='bounded'):
        validate_organize_only_candidate(path)
    path.write_text(SEED_PATH.read_text())
    with pytest.raises(HumanOrganizationError, match='baseline'):
        validate_organize_only_candidate(path, baseline_path=path)


def test_multiple_isolated_sources_cannot_share_candidate_state():
    from concurrent.futures import ThreadPoolExecutor
    source = source_for({'review': 'Exact original Unicode 🧪 e\u0301.'})
    with ThreadPoolExecutor(max_workers=4) as executor:
        values = list(executor.map(lambda _: organize_source(source, allow_offline_fixture=True,
                            require_bubblewrap=True), range(4)))
    assert values[0] and all(value == values[0] for value in values)


@pytest.mark.parametrize('rule', ['        values = {"a", "b"}',
                                  '        values = set(source.field_order)',
                                  '        values = {key for key in source.field_order}',
                                  '        values = source.fields.keys() | source.fields.keys()'])
def test_hash_randomized_iteration_is_not_part_of_rule_language(tmp_path, rule):
    with pytest.raises(HumanOrganizationError):
        validate_organize_only_candidate(changed(tmp_path, rule))


@pytest.mark.parametrize('rule', ['        value = str(enumerate(source.field_order))',
                                  '        value = f"{enumerate(source.field_order)}"',
                                  '        value = "%s" % enumerate(source.field_order)'])
def test_random_iterator_addresses_cannot_influence_rules(tmp_path, rule):
    with pytest.raises(HumanOrganizationError):
        validate_organize_only_candidate(changed(tmp_path, rule))


def test_pure_organizer_deadline_is_candidate_failure_not_model_outage(tmp_path):
    from agentreview.research_v2.failure_policy import failure_detail
    path = changed(tmp_path, '        while True:\n            pass')
    try:
        organize_source(source_for({"review":"Exact human original."}), path, allow_offline_fixture=True, require_bubblewrap=True, timeout_seconds=1)
    except Exception as error:
        assert failure_detail(error, phase="memory_build")["category"] == "candidate"
    else:
        raise AssertionError("An infinite pure organizer must fail")
