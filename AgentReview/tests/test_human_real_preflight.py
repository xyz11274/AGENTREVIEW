"""Offline tests only: no credentials, network or generated text."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json

import pytest

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.human_preflight import PreflightBudget, PURPOSES, LIMITS
from agentreview.research_v2.io import value_sha256, atomic_write_json, read_json
from agentreview.research_v2.llm import completion_payload
from agentreview.research_v2.token_accounting import count_chat_tokens, tokenizer_identity


def plan(config=None):
    config = config or ModelConfig()
    rows = []
    for purpose in PURPOSES:
        messages = [{"role": "user", "content": "Explicit synthetic offline budget fixture: " + purpose}]
        body = {"data_scope": "synthetic_non_evaluation", "test_only": False,
                "purpose": purpose, "messages": copy.deepcopy(messages), "max_tokens": 512,
                "payload": completion_payload(config, messages, max_tokens=512, strict_output=True),
                "model_identity": config.identity()}
        rows.append({"purpose": purpose, "request": body, "request_sha256": value_sha256(body),
                     "local_input_tokens": count_chat_tokens(messages, config)["input_tokens"], "max_tokens": 512})
    return {"protocol": "human-real-preflight-plan-v1", "test_only": False,
            "model_config": config.protocol_config(), "encoder_identity": tokenizer_identity(),
            "limits": dict(LIMITS), "requests": rows}


def test_restart_or_failure_never_refunds_generation_slot(tmp_path):
    p = plan()
    budget = PreflightBudget(tmp_path, p)
    budget.reserve(PURPOSES[0])
    with pytest.raises(ValueError, match="already spent"):
        PreflightBudget(tmp_path, p).reserve(PURPOSES[0])
    for purpose in PURPOSES[1:]:
        budget.reserve(purpose)
    with pytest.raises(ValueError, match="five"):
        budget.reserve(PURPOSES[4])


def test_concurrent_same_purpose_only_one_dispatch(tmp_path):
    budget = PreflightBudget(tmp_path, plan())
    def reserve(_):
        try:
            budget.reserve("empty_memory")
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve, range(8))) == 1


@pytest.mark.parametrize("change", ["output", "input", "scope", "identity"])
def test_budget_and_scope_cannot_be_raised(tmp_path, change):
    p = plan()
    if change == "output":
        p["requests"][0]["max_tokens"] = 513
    elif change == "input":
        p["requests"][0]["local_input_tokens"] = 50001
    elif change == "scope":
        p["requests"][0]["request"]["data_scope"] = "evaluation"
    else:
        p["requests"][0]["request"]["messages"][0]["content"] = "altered"
    with pytest.raises(ValueError):
        PreflightBudget(tmp_path, p)


def test_unexpected_actual_api_input_stops_further_calls(tmp_path):
    budget = PreflightBudget(tmp_path, plan())
    budget.reserve("empty_memory")
    atomic_write_json(tmp_path / "empty_memory" / "outcome.json", {"usage": {"prompt_tokens": 50000}})
    with pytest.raises(ValueError, match="Cumulative"):
        budget.reserve("max_memory")


@pytest.mark.parametrize("change", ["payload_output", "payload_messages", "extra_output", "self_reported_input", "limits", "model"])
def test_actual_dispatched_payload_and_counts_are_revalidated(tmp_path, change):
    p = plan()
    row = p["requests"][0]
    if change == "payload_output": row["request"]["payload"]["max_tokens"] = 513
    elif change == "payload_messages": row["request"]["payload"]["messages"][0]["content"] = "larger unaudited dispatch"
    elif change == "extra_output": row["request"]["payload"]["extra_body"]["max_completion_tokens"] = 4096
    elif change == "self_reported_input": row["local_input_tokens"] = 1
    elif change == "limits": p["limits"]["application_retries"] = 1
    elif change == "model": row["request"]["payload"]["model"] = "other-provider"
    row["request_sha256"] = value_sha256(row["request"])
    with pytest.raises(ValueError):
        PreflightBudget(tmp_path, p)


def test_full_context_capacity_is_not_reduced_to_fit_output(tmp_path):
    p = plan()
    config = ModelConfig(max_model_len=p["requests"][0]["local_input_tokens"] + 511,
                         max_output_tokens=512)
    # The literal complete input plus a fixed 512 output does not fit. Creating
    # the real production-shaped payload itself refuses to compress it.
    with pytest.raises(ValueError, match="never reduced"):
        plan(config)


def test_external_mutation_never_changes_frozen_plan_or_reserved_request(tmp_path):
    p = plan()
    budget = PreflightBudget(tmp_path, p)
    p["requests"][1]["request"]["payload"]["max_tokens"] = 10000
    view = budget.plan
    view["requests"][1]["max_tokens"] = 10000
    first = budget.reserve("empty_memory")
    first["payload"]["max_tokens"] = 10000
    assert budget.reserve("max_memory")["payload"]["max_tokens"] == 512
    assert read_json(tmp_path / "spent-empty_memory.json")["request"]["payload"]["max_tokens"] == 512


def test_disk_plan_and_missing_spent_order_are_not_accepted_as_resume(tmp_path):
    budget = PreflightBudget(tmp_path, plan())
    budget.reserve("empty_memory")
    row = read_json(tmp_path / "spent-empty_memory.json")
    row["attempt"] = 4
    atomic_write_json(tmp_path / "spent-empty_memory.json", row, immutable=False)
    with pytest.raises(ValueError, match="ordering"):
        budget.reserve("max_memory")
    # A changed plan must be rejected even if its self-reported request hash is
    # subsequently updated by the caller.
    changed = budget.plan
    changed["requests"][1]["request"]["messages"][0]["content"] = "changed"
    atomic_write_json(tmp_path / "plan.json", changed, immutable=False)
    with pytest.raises(ValueError, match="Frozen"):
        budget.spent()


def test_partial_restore_loads_no_credential_or_sdk_and_dispatches_nothing(tmp_path, monkeypatch):
    import run_human_real_preflight as module
    p = plan()
    budget = PreflightBudget(tmp_path, p)
    budget.reserve("empty_memory")
    monkeypatch.setattr(module, "synthetic_cases", lambda config: p)
    monkeypatch.setattr(module, "load_credential", lambda *args: pytest.fail("Restoring loaded a credential"))
    result = module.run(tmp_path, ModelConfig(), execute=True)
    assert result["status"] == "restored_no_dispatch"
    assert result["new_generation_attempts"] == result["new_network_requests"] == 0
    assert len(budget.spent()) == 1


def test_http_failure_capture_preserves_body_and_only_safe_headers(tmp_path, monkeypatch):
    import httpx
    from openai import BadRequestError
    from run_human_real_preflight import capture_failure
    secret = "OFFLINE_CREDENTIAL_SHOULD_NEVER_PERSIST_12345"
    monkeypatch.setenv("ARK_API_KEY", secret)
    body = {"error": {"code": "InvalidSubscription", "message": "explicit offline HTTP fault"}}
    response = httpx.Response(400, json=body, request=httpx.Request("POST", "https://example.invalid/v1/chat/completions",
        headers={"Authorization": "Bearer " + secret}), headers={"x-request-id": "offline-req", "authorization": secret})
    failure = capture_failure(BadRequestError("offline SDK diagnostic", response=response, body=body), tmp_path)
    assert failure["http_status"] == 400 and failure["request_id"] == "offline-req"
    assert failure["raw_http_body_saved"] is True
    assert (tmp_path / "http-error-body.raw").read_bytes() == response.content
    assert "authorization" not in failure["safe_response_headers"]
    assert secret not in (tmp_path / "failure-structured.json").read_text()


def test_http_failure_body_needing_redaction_is_never_labelled_raw(tmp_path, monkeypatch):
    import httpx
    from openai import BadRequestError
    from run_human_real_preflight import capture_failure
    secret = "OFFLINE_BODY_SECRET_123456789"
    monkeypatch.setenv("ARK_API_KEY", secret)
    body = {"error": {"message": "api_key=" + secret}}
    response = httpx.Response(400, json=body, request=httpx.Request("POST", "https://example.invalid"))
    failure = capture_failure(BadRequestError("offline SDK diagnostic", response=response, body=body), tmp_path)
    assert failure["raw_http_body_saved"] is False
    assert not (tmp_path / "http-error-body.raw").exists()
    assert secret not in (tmp_path / "http-error-body.redacted.txt").read_text()
    assert secret not in (tmp_path / "failure-structured.json").read_text()


def test_unadmitted_calibration_candidate_remains_pending(tmp_path):
    from run_human_real_preflight import publish_calibration
    result = publish_calibration(tmp_path, ModelConfig())
    assert result["status"] == "failed"
    assert read_json(tmp_path / "calibration-candidate.json")["status"] == "candidate_pending_validation"
    assert not (tmp_path / "calibration-admitted.json").exists()


def test_only_a_complete_strictly_validated_calibration_publishes_verified(tmp_path):
    from run_human_real_preflight import publish_calibration, binding
    from agentreview.research_v2.human_token_admission import validate_token_admission
    config = ModelConfig()
    p = plan(config)
    for row in p["requests"][:3]:
        root = tmp_path / row["purpose"]
        atomic_write_json(root / "request.json", row["request"])
        # Synthetic capture-shaped fixture; no actual model/API is used.
        response = {"test_only": False, "id": "offline-shape-only", "model": config.response_model,
            "usage": {"prompt_tokens": row["local_input_tokens"], "completion_tokens": 1},
            "choices": [{"finish_reason": "stop"}]}
        atomic_write_json(root / "response.json", response)
    result = publish_calibration(tmp_path, config)
    assert result["status"] == "verified"
    assert read_json(tmp_path / "calibration-candidate.json")["status"] == "candidate_pending_validation"
    assert read_json(tmp_path / "calibration-admitted.json")["status"] == "verified"
    with pytest.raises(ValueError, match="verified model/encoder evidence"):
        validate_token_admission(binding(tmp_path / "calibration-candidate.json"), config)


@pytest.mark.parametrize("http_status", [400, 401, 403])
def test_terminal_provider_fault_stops_probes_and_restore_sends_no_extra_calls(tmp_path, monkeypatch, http_status):
    import httpx
    import openai
    import run_human_real_preflight as module
    from openai import APIStatusError
    config = ModelConfig(base_url="https://chosen-api.invalid/v1", model="chosen-request-model",
                         response_model="chosen-response-model", api_key_env="CHOSEN_API_KEY")
    p = plan(config)
    monkeypatch.setattr(module, "synthetic_cases", lambda config: p)
    monkeypatch.setattr(module, "load_credential", lambda *args: monkeypatch.setenv(config.api_key_env, "EXPLICIT_OFFLINE_TEST_KEY"))
    calls = []
    class Transport:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0
            assert kwargs["base_url"] == config.base_url
            assert kwargs["api_key"] == "EXPLICIT_OFFLINE_TEST_KEY"
            self.chat = self.completions = self
        def create(self, **payload):
            calls.append(payload)
            response = httpx.Response(http_status, json={"error": {"code": "InvalidSubscription"}},
                request=httpx.Request("POST", "https://example.invalid/v1/chat/completions"),
                headers={"x-request-id": "offline-" + str(len(calls))})
            raise APIStatusError(f"Error code: {http_status} - offline subscription fault", response=response,
                                 body={"error": {"code": "InvalidSubscription"}})
        def close(self): pass
    monkeypatch.setattr(openai, "OpenAI", Transport)
    summary = module.run(tmp_path, config, execute=True)
    assert len(calls) == summary["generation_attempts"] == 1
    assert calls[0]["model"] == config.model
    assert summary["usage_missing_count"] == 1 and summary["actual_api_input_tokens"] is None
    assert all(o["status"] == "failed" and o["failure"]["http_status"] == http_status for o in summary["outcomes"])
    assert summary["stopped_early"] is True
    assert summary["stop_reason"] == "deterministic_provider_configuration_error"
    assert summary["unattempted_purposes"] == list(PURPOSES[1:])
    assert len(PreflightBudget(tmp_path, p).spent()) == 1
    assert read_json(tmp_path / "calibration-candidate.json")["status"] == "candidate_pending_validation"
    assert summary["token_admission"]["status"] == "failed"
    restored = module.run(tmp_path, config, execute=True)
    assert restored["status"] == "restored_no_dispatch" and len(calls) == 1


@pytest.mark.parametrize("nested", [False, True])
def test_cli_prepares_selected_explicit_model_without_network(tmp_path, monkeypatch, nested):
    import openai
    import run_human_real_preflight as module
    config = ModelConfig(base_url="https://chosen-api.invalid/v1", model="chosen-request-model",
                         response_model="chosen-response-model", api_key_env="CHOSEN_API_KEY",
                         timeout_seconds=7.0)
    document = {"model": config.protocol_config(), "status": "pending"} if nested else config.protocol_config()
    source = atomic_write_json(tmp_path / "explicit-model.json", document)
    root = tmp_path / "prepared"
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: pytest.fail("Preparing a plan opened a network client"))
    monkeypatch.setattr(module, "load_credential", lambda *args: pytest.fail("Preparing loaded credentials"))
    assert module.main(["--output-root", str(root), "--model-config", str(source)]) == 0
    prepared = read_json(root / "plan.json")
    assert prepared["model_config"] == config.protocol_config()
    assert all(row["request"]["payload"]["model"] == config.model and
               row["request"]["model_identity"]["response_model"] == config.response_model
               for row in prepared["requests"])


@pytest.mark.parametrize("fault", ["missing_file_argument", "missing_field", "unknown_field"])
def test_cli_rejects_implicit_or_unknown_model_parameters_before_preparation(tmp_path, monkeypatch, fault):
    import run_human_real_preflight as module
    root = tmp_path / "never-prepared"
    args = ["--output-root", str(root), "--execute"]
    if fault != "missing_file_argument":
        model = ModelConfig().protocol_config()
        if fault == "missing_field":
            model.pop("base_url")
        else:
            model["api_key"] = "test-only-value"
        source = atomic_write_json(tmp_path / "incomplete-model.json", {"model": model})
        args += ["--model-config", str(source)]
    monkeypatch.setattr(module, "run", lambda *args, **kwargs: pytest.fail("Invalid model configuration reached preparation"))
    with pytest.raises(SystemExit) as error:
        module.main(args)
    assert error.value.code == 2
    assert not root.exists()


def test_cli_offline_derivation_needs_no_current_model_configuration(tmp_path, monkeypatch):
    import run_human_real_preflight as module
    calls = []
    monkeypatch.setattr(module, "derive_existing_failures", lambda root, output: calls.append((root, output)) or {"new_real_requests": 0})
    monkeypatch.setattr(module, "load_model_config", lambda *args: pytest.fail("Offline derivation loaded current model configuration"))
    assert module.main(["--output-root", str(tmp_path / "old"), "--derive-existing-failures-only",
                        "--derived-output", str(tmp_path / "derived")]) == 0
    assert calls == [(str(tmp_path / "old"), str(tmp_path / "derived"))]


def test_derived_failure_evidence_never_pretends_to_be_raw_http(tmp_path):
    from run_human_real_preflight import derive_existing_failures
    root = tmp_path / "old"
    budget = PreflightBudget(root, plan())
    budget.reserve("empty_memory")
    original = {"status": "failed", "error": "BadRequestError: Error code: 400 - {'error': {'code': 'InvalidSubscription', 'message': 'Request id: offline-1'}}"}
    atomic_write_json(root / "empty_memory" / "outcome.json", original)
    (root / "empty_memory" / "raw-stream.jsonl").write_bytes(b"")
    derived = derive_existing_failures(root, tmp_path / "derived")
    row = derived["observations"][0]
    assert row["http_status_inferred"] == 400
    assert row["provider_error_code_inferred"] == "InvalidSubscription"
    assert row["provider_request_id_inferred"] == "offline-1"
    assert row["raw_http_error_body_available"] is False
    assert row["evidence_kind"] == "derived_from_saved_SDK_diagnostic_only"
    assert derived["new_real_requests"] == 0 and derived["actual_api_input_tokens"] is None
    assert read_json(root / "empty_memory" / "outcome.json") == original


def test_max_memory_probe_checks_text_and_complete_chat_difference():
    from run_human_real_preflight import synthetic_cases
    config = ModelConfig()
    p = synthetic_cases(config)
    assert 0 < p["synthetic_max_memory_text_tokens"] <= 2048
    assert 0 < p["synthetic_max_memory_chat_difference_tokens"] <= 2048
    rows = {r["purpose"]: r for r in p["requests"]}
    assert rows["max_memory"]["local_input_tokens"] - rows["empty_memory"]["local_input_tokens"] == p["synthetic_max_memory_chat_difference_tokens"]
    assert sum(r["local_input_tokens"] for r in p["requests"]) <= 50000


def test_restore_uses_original_plan_when_probe_generator_changes(tmp_path, monkeypatch):
    import run_human_real_preflight as module
    config = ModelConfig()
    p = plan(config)
    budget = PreflightBudget(tmp_path, p)
    budget.reserve("empty_memory")
    monkeypatch.setattr(module, "synthetic_cases", lambda *args: pytest.fail("Restoring regenerated a frozen probe plan"))
    result = module.run(tmp_path, config, execute=True)
    assert result["status"] == "restored_no_dispatch"
    assert read_json(tmp_path / "plan.json") == p


@pytest.mark.parametrize("fault", ["chunks", "bytes"])
def test_stream_chunk_and_trace_size_faults_are_bounded(monkeypatch, fault):
    import run_human_real_preflight as module
    class Chunk:
        def model_dump(self, **kwargs): return {"payload": "x" * (2 * 1024 * 1024) if fault == "bytes" else "small"}
    deadlines = []
    def stream(client, payload, deadline):
        deadlines.append(deadline)
        yield from (Chunk() for _ in range(4097 if fault == "chunks" else 1))
    monkeypatch.setattr(module, "_stream_chunks", stream)
    before = module.time.monotonic()
    with pytest.raises(ValueError, match="frozen chunk/trace"):
        list(module.bounded_chunks(object(), {}, 1.0))
    assert before < deadlines[0] <= module.time.monotonic() + 1.0
