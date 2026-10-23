"""Actual sandbox/build/read/assembly boundary with explicit offline fixtures.

Uses the pinned local tokenizer and a fake encoder, never a real model service.
"""
import copy
from contextlib import contextmanager

import pytest

from agentreview.research_v2 import human_memory
from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.human_organization import SEED_PATH
from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256
from agentreview.research_v2.memory import retrieve_memory
from agentreview.research_v2.models import Paper
from agentreview.research_v2.review_preparation import prepare_review_invocation
from agentreview.research_v2.shared_experiment import APISharedBackend, binding
from agentreview.reviewer_runtime.sandbox import SandboxSession
from agentreview.reviewer_runtime.toolkit import MemoryToolkit
from test_human_memory_runtime import FakeEmbedding, fixture_corpus


class NoCompletion:
    def complete(self, *args, **kwargs):
        pytest.fail("Preparation/build must not call a generation client")


@pytest.fixture
def forbidden_legacy(monkeypatch):
    commands = []
    original = SandboxSession._command

    def command(self, operation, *args, **kwargs):
        assert operation not in {"read", "restore", "write"}, operation
        commands.append(operation)
        return original(self, operation, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Human adapter called legacy state/read/LLM/AI bootstrap")

    monkeypatch.setattr(SandboxSession, "_command", command)
    monkeypatch.setattr(SandboxSession, "restore", forbidden)
    monkeypatch.setattr(SandboxSession, "read", forbidden)
    monkeypatch.setattr(MemoryToolkit, "llm_completion", forbidden)
    assert not hasattr(APISharedBackend, "_bootstrap")
    monkeypatch.setattr(APISharedBackend, "client", forbidden)
    return commands


@pytest.fixture
def current_paper():
    return Paper("new-paper", "Current Evaluation Paper", "Controlled evaluation of methods.",
                 "# Current Evaluation Paper\n\nCurrent methods and measured results.",
                 {"source_partition": "static"})


def build_fixture(tmp_path, *, text="  Historical guidance: check the experiment.\n\nKeep the limitation conditional. \t", enabled=True):
    corpus = fixture_corpus(text)
    corpus_path = atomic_write_json(tmp_path / "corpus.json", corpus)
    embedding = FakeEmbedding()
    counter, tokenizer = human_memory.token_tools()
    assert tokenizer["method"] == "deepseek-v4.1-local-estimate"
    paths = human_memory.build_human_memory(
        corpus_path=corpus_path, program_path=SEED_PATH, program_version="offline-human-seed",
        output_root=tmp_path / "memory", embedding_client=embedding,
        embedding_identity={"compute_identity": embedding.human_compute_identity},
        memory_enabled=enabled, require_bubblewrap=False, allow_offline_fixture=True,
        token_counter=counter, tokenizer_identity=tokenizer, fixed_baseline=True)
    return corpus, corpus_path, embedding, paths


def runtime():
    model = ModelConfig(max_model_len=65536, max_output_tokens=4096)
    return {"source_mode": "human", "allow_offline_fixture": True,
            "model_context": model.max_model_len, "review_output_tokens": model.max_output_tokens,
            "model_config": model.protocol_config(), "context_max_tokens": 2048}


def retrieve(paper, embedding, path, *, role="QUAL", program_path=SEED_PATH, memory_enabled=True, memory_runtime=None):
    return retrieve_memory(paper=paper, role=role, program_path=program_path,
        snapshot_path=path, embedding_client=embedding,
        embedding_identity={"compute_identity": embedding.human_compute_identity},
        completion_client=NoCompletion(), require_bubblewrap=False,
        memory_enabled=memory_enabled, memory_runtime=runtime() if memory_runtime is None else memory_runtime)


def prepare(tmp_path, paper, embedding, path, *, role="QUAL", enabled=True):
    s2 = tmp_path / "s2.jsonl"
    if not s2.exists():
        s2.write_text('{"paper_id":"new-paper","pool_version":"offline-v1","retrieved_papers":[]}\n')
    return prepare_review_invocation(paper=paper, role=role, program_path=SEED_PATH,
        snapshot_path=path, completion_client=NoCompletion(), frozen_s2_path=s2,
        embedding_client=embedding, embedding_identity={"compute_identity": embedding.human_compute_identity},
        memory_enabled=enabled, memory_runtime=runtime(), require_bubblewrap=False)


def test_real_sandbox_seed_build_role_restore_host_read_and_complete_prompt(tmp_path, current_paper, forbidden_legacy):
    corpus, _, embedding, paths = build_fixture(tmp_path)
    bundle = read_json(tmp_path / "memory/bundle.json")
    receipt = read_json(tmp_path / "memory/build-receipt.json")
    assert receipt["generative_body_requests"] == 0
    assert receipt["coverage"]["character_coverage"] == 1.0
    assert receipt["evidence_kind"] == "offline_validation"
    assert "organize" in forbidden_legacy
    artifact = read_json(paths["QUAL"])
    assert artifact["snapshot_protocol"] == "human-role-memory-v2"
    assert bundle["snapshot_id"] == receipt["snapshot_id"]
    value = retrieve(current_paper, embedding, paths["QUAL"])
    assert value["source_mode"] == "human" and value["context"]
    original = corpus["sources"][0]["fields"]["value.review"]
    for fragment in value["human_read"]["fragments"]:
        assert fragment["text"] == original[fragment["start"]:fragment["end"]]
    prepared = prepare(tmp_path, current_paper, embedding, paths["QUAL"])
    prompt = prepared.messages[1]["content"]
    assert "Historical guidance: check the experiment." in prompt
    assert "Current methods and measured results." in prompt
    assert "[HUMAN REVIEW " in prompt
    assert "[REVIEW EXPERIENCE]" not in prompt
    assert "[MEMORY ALWAYS-ON KNOWLEDGE]" not in prompt
    assert "[MEMORY RESPONSE INSTRUCTION]" not in prompt
    assert "plan_review" in forbidden_legacy
    budget = prepared.retrieval_provenance["assembly"]["human_budget"]
    assert budget["memory_delta"] > 0 and budget["memory_delta"] <= 2048
    assert budget["input_tokens"] + budget["output_tokens"] <= 65536


@pytest.mark.parametrize("disabled", [True, False], ids=["disabled", "empty-role"])
def test_disabled_or_single_role_empty_has_no_memory_template_or_query_encoding(tmp_path, current_paper, forbidden_legacy, disabled):
    _, _, embedding, paths = build_fixture(tmp_path,
        text="Quality:\nHistorical experiment guidance only.", enabled=not disabled)
    before = len(embedding.calls)
    role = "QUAL" if disabled else "POL"
    value = retrieve(current_paper, embedding, paths[role], role=role, memory_enabled=not disabled)
    assert value["context"] == "" and value["memory_enabled"] is False
    assert value["human_read"]["provenance"]["empty_reason"] == ("memory_disabled" if disabled else "index_empty")
    prepared = prepare(tmp_path, current_paper, embedding, paths[role], role=role, enabled=not disabled)
    assert len(embedding.calls) == before
    prompt = prepared.messages[1]["content"]
    assert "[HUMAN REVIEW " not in prompt and "[REVIEW EXPERIENCE]" not in prompt
    assert "[MEMORY ALWAYS-ON KNOWLEDGE]" not in prompt
    assert "[HUMAN MEMORY EVIDENCE RULE]" not in prompt
    assert prepared.retrieval_provenance["assembly"]["human_budget"]["memory_delta"] == 0


def test_fixture_needs_explicit_runtime_opt_in(tmp_path, current_paper, forbidden_legacy):
    _, _, embedding, paths = build_fixture(tmp_path)
    with pytest.raises(ValueError, match="explicit test opt-in"):
        retrieve(current_paper, embedding, paths["QUAL"], memory_runtime={"source_mode":"human"})


@pytest.mark.parametrize("change", ["role", "candidate", "outer-hash", "bundle-hash"])
def test_role_candidate_and_snapshot_identity_fail_before_read(tmp_path, current_paper, forbidden_legacy, change):
    _, _, embedding, paths = build_fixture(tmp_path)
    path = paths["QUAL"]
    if change == "role":
        with pytest.raises(ValueError, match="role mismatch"):
            retrieve(current_paper, embedding, path, role="CLAR")
    elif change == "candidate":
        other = tmp_path / "other.py"
        other.write_text(SEED_PATH.read_text() + "\n# different program bytes\n")
        with pytest.raises(ValueError, match="candidate/role mismatch"):
            retrieve(current_paper, embedding, path, program_path=other)
    else:
        artifact = read_json(path)
        if change == "outer-hash":
            artifact["program_version"] = "altered"
        else:
            artifact["bundle"]["sha256"] = "0" * 64
            artifact["snapshot_id"] = value_sha256({k: v for k, v in artifact.items() if k != "snapshot_id"})
        atomic_write_json(path, artifact, immutable=False)
        with pytest.raises(ValueError, match="identity|binding"):
            retrieve(current_paper, embedding, path)


def test_backend_human_build_uses_real_organizer_and_never_ai_bootstrap(tmp_path, forbidden_legacy, monkeypatch):
    corpus = fixture_corpus("Historical experiment guidance.")
    corpus_path = atomic_write_json(tmp_path / "corpus.json", corpus)
    encoder = FakeEmbedding()
    backend = object.__new__(APISharedBackend)
    backend.root = tmp_path / "host"
    backend.config = {"memory_source": {"corpus": binding(corpus_path)}}
    backend.require_bubblewrap = False
    from types import SimpleNamespace
    backend.protocol = SimpleNamespace(verified_corpus=None)
    backend._authorize_human_snapshots = lambda paths: None  # explicit offline-only harness
    backend.embedding = lambda: (encoder, {"compute_identity": encoder.human_compute_identity})
    # Production backend intentionally has no fixture escape hatch. This
    # explicit test wrapper still executes the complete host implementation.
    original = human_memory.build_human_memory
    calls = []

    def offline_build(**kwargs):
        calls.append(copy.deepcopy({k: v for k, v in kwargs.items() if k != "embedding_client"}))
        return original(**kwargs, allow_offline_fixture=True)

    monkeypatch.setattr(human_memory, "build_human_memory", offline_build)
    candidate = {"candidate_id": "human-seed", "program": binding(SEED_PATH),
                 "seed_kind": "human-rule-field-paragraph-v1", "revision": 0}
    paths = backend._human_build(candidate, epoch=0, memory_enabled=True)
    assert set(paths) == {"QUAL", "CLAR", "SIGN", "ORIG", "POL"}
    assert len(calls) == 1 and calls[0]["fixed_baseline"] is True
    assert read_json(paths["QUAL"])["offline_fixture"] is True
    assert "organize" in forbidden_legacy


def test_human_ast_violation_returns_validation_feedback_and_uses_mstar_repair(tmp_path, forbidden_legacy):
    """A bad frozen-surface edit must enter repair, rather than interrupt Mstar."""
    from agentreview.research_v2.token_accounting import count_chat_tokens
    original = SEED_PATH.read_text()
    invalid = original.replace('ALWAYS_ON_KNOWLEDGE = "Ground every judgment in the Frozen Paper."',
                               'ALWAYS_ON_KNOWLEDGE = "forbidden changed policy"')
    assert invalid != original
    model = ModelConfig(max_model_len=65536, max_output_tokens=4096)

    class OfflineReflection:
        def __init__(self):
            self.prompts = []

        def count_chat_tokens(self, messages):
            return count_chat_tokens(messages, model)

        def complete(self, messages, **kwargs):
            self.prompts.append(messages)
            return "```python\n" + (invalid if len(self.prompts) == 1 else original) + "\n```"

    client = OfflineReflection()

    @contextmanager
    def reflection_client(directory):
        yield client

    backend = object.__new__(APISharedBackend)
    backend.human = True
    backend.model = model
    backend.config = {"evolution": {}, "memory_source": {}, "output_budgets": {"specialist": 4096, "meta": 4096, "reflection": 4096}}
    backend.human_matched_reads = {}
    backend.human_context_id = "explicit-offline-reflection-context"
    backend.reflection_client = reflection_client
    parent = {"candidate_id": "human-parent", "program": binding(SEED_PATH),
              "program_sha256": binding(SEED_PATH)["sha256"], "seed": "human-rule-field-paragraph-v1",
              "seed_kind": "human-rule-field-paragraph-v1", "static_score": 2.0, "round": 0}
    from agentreview.research_v2.mstar_adapter import ReflectionFailure
    with pytest.raises(ReflectionFailure) as failed:
        backend.propose(parent=parent, feedback={"contract_failure": {"error": "offline contract check"}},
                        history={}, directory=tmp_path / "proposal")
    assert failed.value.repair_exhausted is False
    assert len(client.prompts) == 1  # no hidden compile-fix loop inside a proposal
    candidate = backend.propose(parent=parent, feedback={"contract_failure": {"error": str(failed.value)}},
                                history={}, directory=tmp_path / "one-ledger-authorized-repair")
    assert len(client.prompts) == 2
    assert "only KnowledgeBase.organize" in client.prompts[1][1]["content"]
    assert read_json(tmp_path / "one-ledger-authorized-repair/mstar-trace.json")["status"] == "complete"
    assert read_json(tmp_path / "proposal/mstar-trace.json")["events"][1]["error"]
    assert read_json(candidate["program"]["path"].replace("program.py", "program.source.json"))["code"]
