"""Exact newly approved search/repair/send/output semantics, offline only."""
from types import SimpleNamespace

import pytest

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.experiment_requests import PersistentCompletionClient, ExperimentRequestFailure
from agentreview.research_v2.failure_policy import FailureController, FailureLimits, EvolutionBudgetExhausted
from agentreview.research_v2.io import atomic_write_json, read_json
from agentreview.research_v2.shared_experiment import APISharedBackend


def test_zero_round_repairs_does_not_remove_each_candidate_one_repair(tmp_path):
    controller = FailureController(tmp_path / "policy.json", limits=FailureLimits(
        candidate_repairs=1, round_repairs=0, candidate_failures=3))
    controller.require_running()
    for candidate in ("new-1", "new-2", "new-3"):
        assert controller.reserve_repair(operation_id="repair-" + candidate, candidate_id=candidate)
        assert not controller.reserve_repair(operation_id="extra-" + candidate, candidate_id=candidate)
    assert controller.value["repair_budget"] == {"used": 0, "limit": 0}
    controller.require_running()
    with pytest.raises(EvolutionBudgetExhausted):
        controller.reserve_repair(operation_id="forbidden-round-repair")


def test_old_combined_failure_ledger_is_rejected_without_migration(tmp_path):
    path = atomic_write_json(tmp_path / "policy.json", {"protocol": "research-v2-failure-policy-v1"})
    with pytest.raises(ValueError, match="protocol mismatch"):
        FailureController(path)


def test_three_new_candidate_attempts_count_failures_and_exclude_seed(tmp_path):
    from test_research_v2_shared_evolution import Backend, protocol
    from agentreview.research_v2.shared_evolution import SharedEvolution
    backend = Backend()
    backend.invalid.update("candidate-" + str(i).zfill(4) for i in range(1, 4))
    result = SharedEvolution(protocol=protocol(attempts=3, round_repairs=0, candidate_failures=3),
        output_root=tmp_path, backend=backend).run()
    assert len(result["attempts"]) == 3
    assert {a["status"] for a in result["attempts"].values()} == {"candidate_failed"}
    assert len(backend.proposals) == 6  # 3 original proposals + one repair each
    assert len([r for r in result["recipes"].values() if r["kind"] == "candidate"]) == 3
    assert "candidate-0004" not in result["recipes"]
    policy = read_json(tmp_path / "failure-policy.json")
    assert policy["repair_budget"]["used"] == 0
    assert policy["candidate_failure_budget"]["used"] == 3


def test_stage_allowances_are_independent_from_original_model_capacity():
    backend = object.__new__(APISharedBackend)
    backend.model = ModelConfig(max_output_tokens=16384)
    backend.config = {"output_budgets": {"specialist": 4096, "meta": 8192, "reflection": 8192}, "memory_source": {}}
    backend.human_matched_reads, backend.human_context_id = {}, "TEST_ONLY"
    runtime = backend.memory_runtime()
    assert backend.output_tokens("specialist") == 4096
    assert backend.output_tokens("meta") == 8192
    assert runtime["review_output_tokens"] == 4096
    assert runtime["model_config"]["max_output_tokens"] == 16384
    assert backend.model.max_output_tokens == 16384


def test_explicit_approved_experiment_budget_counts_125_as_build_only():
    from prepare_human_preflight_config import experiment_budget
    result = experiment_budget()
    assert result["human_build_papers"] == 125
    assert result["evaluation_papers"]["unique_evaluation_papers"] == 35
    assert result["total_paper_review_invocations_without_candidate_repairs"] == 115
    assert result["base_specialist_logical_requests"] == 575
    assert result["base_meta_logical_requests"] == 115
    assert result["maximum_generation_logical_requests_excluding_coco"] == 786
    assert result["maximum_actual_generation_sends_excluding_coco"] == 1572
    assert result["review_output_tokens_upper_bound_with_send_limit"] == 7454720
    assert result["total_monetary_budget"] == "unknown"
    assert result["fixed_output_tokens"]["reflection"] is None


def test_only_temporary_errors_permit_a_second_actual_send(tmp_path, monkeypatch):
    from test_research_v2_experiment_requests import Client, invoke
    from agentreview.research_v2 import experiment_requests
    monkeypatch.setattr(experiment_requests.time, "sleep", lambda _: None)
    for kind, error, sends in (("deterministic", ValueError("bad input"), 1),
                                ("temporary", TimeoutError("temporary"), 2)):
        client = Client([error])
        wrapped = PersistentCompletionClient(client, tmp_path / kind, identity={"test_only": True}, max_attempts=2)
        if sends == 1:
            with pytest.raises(ExperimentRequestFailure):
                invoke(wrapped)
        else:
            assert invoke(wrapped) == "complete review"
        assert client.calls == sends


def test_unknown_interrupted_request_cannot_retry_on_resume(tmp_path, monkeypatch):
    from test_research_v2_experiment_requests import Client, invoke
    from agentreview.research_v2 import experiment_requests
    client = Client([KeyboardInterrupt("unknown dispatch outcome")])
    # Client fixture raises BaseException to imitate an interrupted live send.
    wrapped = PersistentCompletionClient(client, tmp_path, identity={"test_only": True}, max_attempts=2)
    with pytest.raises(KeyboardInterrupt):
        invoke(wrapped)
    assert client.calls == 1
    with pytest.raises(ExperimentRequestFailure):
        invoke(wrapped)
    assert client.calls == 1


def test_protocol_accepts_independent_approved_stage_budgets_and_zero_round_repairs():
    from test_research_v2_experiment_protocol import ExperimentProtocolTest
    from agentreview.research_v2.experiment_protocol import load_experiment_protocol, ExperimentProtocolError
    fixture = ExperimentProtocolTest()
    fixture.setUp()
    try:
        fixture.config["model"]["max_output_tokens"] = 16384
        fixture.config["output_budgets"] = {"specialist": 4096, "meta": 8192, "reflection": 8192}
        fixture.config["human_comparison"]["output_tokens"] = 4096
        fixture.config["failure_policy"].update(round_repairs=0, candidate_repairs=1, request_attempts=2)
        # Model identity change requires an independently rebound unit calibration input.
        from human_source_test_support import install_token_calibration_fixture
        install_token_calibration_fixture(fixture)
        fixture.rewrite_config()
        protocol = load_experiment_protocol(fixture.config_path)
        assert protocol.document["output_budgets"] == {"specialist": 4096, "meta": 8192, "reflection": 8192}
        fixture.config["output_budgets"]["meta"] = 16385
        fixture.rewrite_config()
        with pytest.raises(ExperimentProtocolError, match="exceeds model API"):
            load_experiment_protocol(fixture.config_path)
    finally:
        fixture.tearDown()


def test_human_frozen_s2_requires_only_three_evaluation_views_not_build():
    from test_research_v2_experiment_protocol import ExperimentProtocolTest
    from agentreview.research_v2.experiment_protocol import load_experiment_protocol, ExperimentProtocolError
    fixture = ExperimentProtocolTest()
    fixture.setUp()
    try:
        fixture.add_s2_assets()
        protocol = load_experiment_protocol(fixture.config_path)
        assert set(protocol.document["non_memory_conditions"]["frozen_s2"]) == {"static", "rotating", "sealed_test"}
        fixture.config["non_memory_conditions"]["frozen_s2"]["build"] = fixture.config["non_memory_conditions"]["frozen_s2"]["static"]
        fixture.rewrite_config()
        with pytest.raises(ExperimentProtocolError, match="human build has no S2"):
            load_experiment_protocol(fixture.config_path)
    finally:
        fixture.tearDown()
