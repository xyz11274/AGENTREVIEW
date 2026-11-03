"""Explicit offline-only concrete-backend harness, never production admission.

The production protocol loader still verifies its local raw/evidence fixture.
Build/read receipts use a separate corpus marked offline_fixture and a fake
encoder; no fake identity is accepted by the admitted-corpus materializer.
"""
from pathlib import Path

from agentreview.research_v2.human_memory import build_human_memory, validate_role_snapshot
from agentreview.research_v2.io import atomic_write_json, read_json
from test_human_memory_runtime import FakeEmbedding, fixture_corpus


def install_offline_human_backend(backend, monkeypatch):
    corpus = fixture_corpus("Exact offline historical human original.\n\nCheck current-paper evidence.")
    corpus_path = atomic_write_json(backend.root / "offline-fixtures" / "corpus.json", corpus)
    encoder = FakeEmbedding()
    identity = {"provider": "explicit-offline-test-double", "model": "explicit-offline-fake",
                "revision": "fixture-v1", "compute_identity": encoder.human_compute_identity}

    def embedding():
        return encoder, identity

    def authorize(paths, **kwargs):
        for path in paths.values():
            artifact = validate_role_snapshot(read_json(path))
            assert artifact["offline_fixture"] is True, "Test harness must never authorize an admitted snapshot"
            assert artifact["corpus_id"] == corpus["corpus_id"]

    def build(candidate, *, epoch, memory_enabled):
        directory = (backend.root / "memory" / f"e{epoch}" / candidate["candidate_id"] /
                     f"r{candidate.get('revision', 0)}" / ("enabled" if memory_enabled else "empty"))
        paths = build_human_memory(
            corpus_path=corpus_path, program_path=Path(candidate["program"]["path"]),
            program_version=candidate["candidate_id"], output_root=directory,
            embedding_client=encoder if memory_enabled else None,
            embedding_identity=identity if memory_enabled else None,
            memory_enabled=memory_enabled, require_bubblewrap=False,
            allow_offline_fixture=True,
            fixed_baseline=candidate["seed_kind"] == "human-rule-field-paragraph-v1")
        authorize(paths)
        return paths

    original_runtime = backend.memory_runtime

    def runtime(**kwargs):
        return {**original_runtime(**kwargs), "allow_offline_fixture": True,
                "evidence_kind": "offline-validation-test-doubles"}

    monkeypatch.setattr(backend, "embedding", embedding)
    monkeypatch.setattr(backend, "_human_build", build)
    monkeypatch.setattr(backend, "_authorize_human_snapshots", authorize)
    monkeypatch.setattr(backend, "memory_runtime", runtime)
    return encoder
