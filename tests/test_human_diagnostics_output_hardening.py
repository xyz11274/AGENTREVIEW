"""Offline failures exercise diagnostics without exposing fixture credentials."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from agentreview.research_v2 import experiment_requests, execution_telemetry, llm
from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.failure_policy import failure_detail


FIXTURE_SECRET = "offline-fixture-credential-112233"


class Endpoint:
    def __init__(self, *, remaining=5, error=None):
        self.remaining = remaining
        self.error = error
        self.calls = []

    def count_chat_tokens(self, messages):
        return {"input_tokens": 100 - self.remaining, "max_model_len": 100}

    def complete(self, messages, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return "ordinary raw model review"


def test_sdk_errors_never_persist_environment_or_bearer_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("OFFLINE_FIXTURE_KEY", FIXTURE_SECRET)
    monkeypatch.setenv("AGENTREVIEW_TELEMETRY_ROOT", str(tmp_path / "telemetry"))
    monkeypatch.setattr(experiment_requests, "retry_delay", lambda *a: 0)
    endpoint = Endpoint(error=TimeoutError(
        f"SDK failed {FIXTURE_SECRET}; Authorization: Bearer fixture-bearer-credential; "
        "api_key='fixture-api-credential'"))
    client = experiment_requests.PersistentCompletionClient(
        endpoint, tmp_path / "requests", identity={}, max_attempts=2)
    with pytest.raises(experiment_requests.ExperimentRequestFailure):
        client.complete([], max_tokens=4, component="mstar_reflection")
    stored = "\n".join(path.read_text() for path in tmp_path.rglob("*.json*"))
    assert FIXTURE_SECRET not in stored
    assert "fixture-bearer-credential" not in stored
    assert "fixture-api-credential" not in stored


def test_failure_records_and_nested_diagnostics_redact_only_diagnostics(monkeypatch):
    monkeypatch.setenv("OFFLINE_FIXTURE_TOKEN", FIXTURE_SECRET)
    error = RuntimeError(f"provider diagnostic: {FIXTURE_SECRET}")
    error.reflection = {"error": f"Bearer {FIXTURE_SECRET}"}
    error.failure_record = {"stderr": f"api_key={FIXTURE_SECRET}"}
    record = failure_detail(error, phase="shared_runtime")
    assert FIXTURE_SECRET not in str(record)
    assert "[REDACTED]" in str(record)


def test_telemetry_span_and_cause_chain_redact_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("OFFLINE_FIXTURE_PASSWORD", FIXTURE_SECRET)
    monkeypatch.setenv("AGENTREVIEW_TELEMETRY_ROOT", str(tmp_path))
    with pytest.raises(RuntimeError):
        with execution_telemetry.span("offline_failure"):
            raise RuntimeError(f"provider {FIXTURE_SECRET}")
    with pytest.raises(RuntimeError):
        with execution_telemetry.RequestTrace(tmp_path / "attempt.progress.json"):
            try:
                raise ValueError(f"Bearer {FIXTURE_SECRET}")
            except ValueError as cause:
                raise RuntimeError(f"wrapper {FIXTURE_SECRET}") from cause
    stored = "\n".join(path.read_text() for path in tmp_path.rglob("*.json*"))
    assert FIXTURE_SECRET not in stored


@pytest.mark.parametrize("component", ["specialist_review", "specialist_review:QUAL", "meta_synthesis:final"])
def test_persistent_review_fixed_output_fails_before_dispatch(component, tmp_path):
    endpoint = Endpoint(remaining=5)
    client = experiment_requests.PersistentCompletionClient(endpoint, tmp_path, identity={}, max_attempts=2)
    with pytest.raises(experiment_requests.ExperimentRequestFailure, match="[Ff]ixed"):
        client.complete([], max_tokens=10, component=component)
    assert endpoint.calls == []


def test_generic_tool_output_capacity_still_uses_remaining_context(tmp_path):
    endpoint = Endpoint(remaining=5)
    client = experiment_requests.PersistentCompletionClient(endpoint, tmp_path, identity={}, max_attempts=1)
    assert client.complete([], max_tokens=10, component="mstar_reflection")
    assert endpoint.calls[0]["max_tokens"] == 5


def test_direct_review_client_cannot_reduce_frozen_output(monkeypatch):
    monkeypatch.setattr(llm, "count_chat_tokens", lambda *a: {"input_tokens": 95, "max_model_len": 100})
    client = llm.OpenAICompletionClient.__new__(llm.OpenAICompletionClient)
    client.config = replace(ModelConfig(), max_model_len=100, max_output_tokens=50)
    client.client = SimpleNamespace()
    monkeypatch.setattr(llm, "request_slot", lambda *a: pytest.fail("capacity failure must precede API admission"))
    with pytest.raises(ValueError, match="[Ff]ixed"):
        client.complete([], max_tokens=10, component="specialist_review:QUAL")


def test_strict_payload_opt_in_keeps_generic_default(monkeypatch):
    monkeypatch.setattr(llm, "count_chat_tokens", lambda *a: {"input_tokens": 95, "max_model_len": 100})
    config = replace(ModelConfig(), max_model_len=100, max_output_tokens=50)
    assert llm.completion_payload(config, [], max_tokens=10)["max_tokens"] == 5
    with pytest.raises(ValueError, match="[Ff]ixed"):
        llm.completion_payload(config, [], max_tokens=10, strict_output=True)


def test_successful_raw_model_output_is_not_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("OFFLINE_FIXTURE_SECRET", FIXTURE_SECRET)
    endpoint = Endpoint(remaining=50)
    endpoint.complete = lambda *a, **kw: f"verbatim raw review {FIXTURE_SECRET}"
    client = experiment_requests.PersistentCompletionClient(endpoint, tmp_path, identity={}, max_attempts=1)
    assert FIXTURE_SECRET in client.complete([], max_tokens=10, component="specialist_review")
    assert FIXTURE_SECRET in next(tmp_path.rglob("response.json")).read_text()


@pytest.mark.parametrize("name", ["TASK_API_KEY", "TASKTOKEN", "TASKSECRET", "TASKPASSWORD"])
def test_environment_secret_suffixes_and_minimum_length(name, monkeypatch):
    from agentreview.research_v2.redact_errors import redact_error_text
    monkeypatch.setenv(name, FIXTURE_SECRET)
    monkeypatch.setenv("TASK_SHORT_KEY", "tiny")
    assert redact_error_text(f"failure {FIXTURE_SECRET}; tiny") == "failure [REDACTED]; tiny"


def test_credentials_in_json_reprs_are_redacted_without_environment():
    from agentreview.research_v2.redact_errors import redact_error_text, redact_diagnostic
    text = "{'Authorization': 'Bearer fixture-header-value', 'api_key': 'fixture-api-value'}"
    safe = redact_error_text(text)
    assert "fixture-header-value" not in safe
    assert "fixture-api-value" not in safe
    nested = redact_diagnostic({"api_key": "fixture-api-value", "response": {"password": "fixture-pass-value"}})
    assert nested == {"api_key": "[REDACTED]", "response": {"password": "[REDACTED]"}}


def test_fixed_output_cache_replay_rechecks_current_capacity(tmp_path):
    endpoint = Endpoint(remaining=20)
    client = experiment_requests.PersistentCompletionClient(endpoint, tmp_path, identity={}, max_attempts=1)
    assert client.complete([], max_tokens=10, component="meta_synthesis")
    endpoint.remaining = 5
    with pytest.raises(experiment_requests.ExperimentRequestFailure, match="[Ff]ixed"):
        client.complete([], max_tokens=10, component="meta_synthesis")
    assert len(endpoint.calls) == 1


def test_fixed_output_cache_rejects_forged_reduced_budget(tmp_path):
    from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256
    endpoint = Endpoint(remaining=20)
    client = experiment_requests.PersistentCompletionClient(endpoint, tmp_path, identity={}, max_attempts=1)
    assert client.complete([], max_tokens=10, component="specialist_review:POL")
    path = next(tmp_path.rglob("response.json"))
    result = read_json(path)
    body = {key: value for key, value in result.items() if key != "response_sha256"}
    body["effective_max_tokens"] = 5
    atomic_write_json(path, {**body, "response_sha256": value_sha256(body)}, immutable=False)
    with pytest.raises(experiment_requests.ExperimentRequestFailure, match="integrity"):
        client.complete([], max_tokens=10, component="specialist_review:POL")
    assert len(endpoint.calls) == 1


def test_fixed_output_with_exact_available_capacity_keeps_requested_budget(tmp_path):
    endpoint = Endpoint(remaining=10)
    client = experiment_requests.PersistentCompletionClient(endpoint, tmp_path, identity={}, max_attempts=1)
    assert client.complete([], max_tokens=10, component="specialist_review:SIGN")
    assert endpoint.calls[0]["max_tokens"] == 10


def test_coco_stage_failure_redacts_secrets_without_changing_retry_semantics(monkeypatch):
    from agentreview.research_v2.development_coco import _stage_failure
    monkeypatch.setenv('AUDIT_API_KEY', FIXTURE_SECRET)
    record = _stage_failure('evaluation', RuntimeError('API timeout Authorization: Bearer '+FIXTURE_SECRET))
    assert FIXTURE_SECRET not in __import__('json').dumps(record)
    assert record['category'] == 'shared_runtime'
    assert record['retryable'] is True and record['failure_kind'] == 'timeout'
