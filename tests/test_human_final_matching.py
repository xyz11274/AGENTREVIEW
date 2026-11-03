"""Real host final preparation/replay with fake encoding and no completions."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentreview.research_v2 import human_memory
from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.constants import ROLES
from agentreview.research_v2.human_organization import SEED_PATH
from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256, file_sha256
from agentreview.research_v2.models import Paper
from agentreview.research_v2.review_preparation import prepare_review_invocation
from agentreview.research_v2.shared_experiment import APISharedBackend, binding
from test_human_memory_runtime import FakeEmbedding, fixture_corpus
from test_human_memory_adapter import forbidden_legacy, NoCompletion


FIXED = "seed-human-rule-field-paragraph-v1"
EMPTY = "no-memory-human-rule-field-paragraph-v1"


def backend_fixture(tmp_path, *, identical_program=False):
    corpus = fixture_corpus("Quality:\nHistorical experiment guidance; verify against the current paper.")
    corpus_path = atomic_write_json(tmp_path/"corpus.json", corpus)
    evolved_program = tmp_path/"evolved.py"
    evolved_program.write_text(SEED_PATH.read_text() + ("" if identical_program else
        "\n# explicit offline frozen candidate identity\n"))
    encoder = FakeEmbedding()
    counter, tokenizer = human_memory.token_tools()
    candidates, snapshots = {}, {}
    for name, path, enabled in ((FIXED, SEED_PATH, True), ("champion", evolved_program, True), (EMPTY, SEED_PATH, False)):
        candidate = {"candidate_id": name, "program": binding(path), "program_sha256": file_sha256(path),
                     "seed_kind": "human-rule-field-paragraph-v1" if name != "champion" else "evolved", "revision": 0}
        candidates[name] = candidate
        paths = human_memory.build_human_memory(corpus_path=corpus_path, program_path=path, program_version=name,
            output_root=tmp_path/"build"/name, embedding_client=encoder,
            embedding_identity={"compute_identity": encoder.human_compute_identity},
            memory_enabled=enabled, require_bubblewrap=False, allow_offline_fixture=True,
            token_counter=counter, tokenizer_identity=tokenizer, fixed_baseline=enabled and name == FIXED,
            vector_cache_root=tmp_path/"vectors")
        snapshots[name] = {r: binding(path) for r, path in paths.items()}
    rows = []
    for pid in ("eval-a", "eval-b"):
        paper = Paper(pid, "Current "+pid, "Fixed query abstract.", "# Current paper\n\nControlled methods and measured results.")
        path = atomic_write_json(tmp_path/(pid+".json"), paper.to_dict())
        rows.append({"paper_id": pid, "paper": binding(path)})
    s2 = tmp_path/"s2.jsonl"
    import json
    s2.write_text("".join(json.dumps({"paper_id": row["paper_id"], "pool_version": "offline-v1", "retrieved_papers": []})+"\n" for row in rows))
    model = ModelConfig(max_model_len=65536, max_output_tokens=4096)
    runtime = {"source_mode": "human", "allow_offline_fixture": True, "model_context": model.max_model_len,
               "review_output_tokens": model.max_output_tokens, "model_config": model.protocol_config(),
               "context_max_tokens": 2048}
    backend = object.__new__(APISharedBackend)
    backend.root = tmp_path/"experiment"
    backend.human = True
    backend.model = model
    backend.config = {"experiment_id": "explicit-offline-final-test",
                      "memory_source": {"vector_cache_root": str(tmp_path/"vectors")},
                      "output_budgets": {"specialist": 4096, "meta": 4096, "reflection": 4096}}
    backend.require_bubblewrap = False
    backend.frozen_system = binding(atomic_write_json(tmp_path/"system.frozen.json",
        {"status": "explicit_offline_frozen_system"}))
    backend.frozen_snapshots = snapshots
    backend.human_matched_reads = {}
    backend.human_context_id = "explicit-offline-final-context"
    backend._authorize_human_snapshots = lambda paths, **kwargs: None  # fixture-only trust boundary
    backend.protocol = SimpleNamespace(protocol_sha256="e"*64, records=lambda split: rows if split == "sealed_test" else [])
    backend.embedding = lambda: (encoder, {"compute_identity": encoder.human_compute_identity})
    backend._paper = lambda row: Path(row["paper"]["path"])
    backend._s2 = lambda split: (s2, None)
    backend.memory_runtime = lambda **kwargs: {
        **APISharedBackend.memory_runtime(backend, **kwargs), "allow_offline_fixture": True}
    recipes = {name: {"key": name, "candidate": candidate, "paper_ids": [r["paper_id"] for r in rows],
                      "split": "sealed_test", "memory_enabled": name != EMPTY,
                      "kind": "no_memory" if name == EMPTY else "evolved" if name == "champion" else "seed"}
               for name, candidate in candidates.items()}
    return backend, recipes, rows, encoder


def test_backend_prepares_all_papers_and_five_roles_before_generation_and_replays_resume(tmp_path, forbidden_legacy):
    backend, recipes, rows, encoder = backend_fixture(tmp_path)
    table_path = backend._prepare_human_final_matching(recipes)
    table = read_json(table_path)
    assert table["prepared_before_generation"] is True
    assert len(table["pairs"]) == len(rows)*len(ROLES) == 10
    assert len(backend.human_matched_reads) == 20
    assert "plan_review" in forbidden_legacy and "organize" in forbidden_legacy
    first = {ref["path"]: (Path(ref["path"]).read_bytes(), Path(ref["path"]).stat().st_mtime_ns)
             for ref in table["pairs"]}
    # POL and other unmatched role stores are retained as t=0 pairs, never
    # removed from the evaluation cohort or silently turned into failures.
    assert sum(read_json(ref["path"])["match"]["t"] == 0 for ref in table["pairs"]) == 8
    calls_before_resume = len(encoder.calls)
    resumed = backend._prepare_human_final_matching(recipes)
    assert read_json(resumed) == table
    for path, (raw, mtime) in first.items():
        assert Path(path).read_bytes() == raw
        assert Path(path).stat().st_mtime_ns == mtime
    # Repeated query encoding may be a cache hit when a shared exact-vector
    # cache is wired; these fake calls are actual encoding work, never LLM calls.
    assert len(encoder.calls) >= calls_before_resume


def test_actual_final_replay_updates_complete_messages_and_n_stays_empty(tmp_path, forbidden_legacy):
    backend, recipes, rows, encoder = backend_fixture(tmp_path)
    backend._prepare_human_final_matching(recipes)
    paper = Paper.from_dict(read_json(rows[0]["paper"]["path"]))
    s2, intervention = backend._s2("sealed_test")
    for name in (FIXED, "champion", EMPTY):
        candidate = recipes[name]["candidate"]
        prepared = prepare_review_invocation(paper=paper, role="QUAL", program_path=candidate["program"]["path"],
            snapshot_path=backend.frozen_snapshots[name]["QUAL"]["path"], completion_client=NoCompletion(),
            frozen_s2_path=s2, s2_intervention=intervention, embedding_client=encoder,
            embedding_identity={"compute_identity": encoder.human_compute_identity},
            require_bubblewrap=False, memory_enabled=name != EMPTY,
            memory_runtime=backend._review_memory_runtime(recipes[name], rows[0], "QUAL"))
        assembly = prepared.retrieval_provenance["assembly"]
        descriptor = assembly["render_parts"]
        assert "\n\n".join(descriptor["parts"][k] for k in descriptor["order"] if descriptor["parts"][k]) == prepared.messages[1]["content"]
        if name == EMPTY:
            assert "human_matching" not in prepared.retrieval_provenance
            assert "[HUMAN REVIEW " not in prepared.messages[1]["content"]
            assert assembly["human_budget"]["memory_delta"] == 0
        else:
            match = backend._review_memory_runtime(recipes[name], rows[0], "QUAL")["matched_read"]
            assert value_sha256(prepared.messages) == match["record"]["arms"][match["arm"]]["matched_messages_sha256"]


def test_direct_final_assess_without_full_quota_table_is_rejected_before_any_generation(tmp_path, forbidden_legacy):
    backend, recipes, _, _ = backend_fixture(tmp_path)
    with pytest.raises(ValueError, match="all frozen matched quota pairs"):
        backend.assess(recipes[FIXED], epoch=0)


def test_prepare_requires_frozen_system_before_accessing_sealed_evaluation(tmp_path, forbidden_legacy):
    backend, recipes, _, _ = backend_fixture(tmp_path)
    backend.frozen_system = None
    with pytest.raises(ValueError, match="frozen"):
        backend._prepare_human_final_matching(recipes)


def test_equal_source_bytes_still_keep_fixed_and_evolved_candidate_quota_identity(tmp_path, forbidden_legacy):
    backend, recipes, rows, _ = backend_fixture(tmp_path, identical_program=True)
    assert recipes[FIXED]["candidate"]["program_sha256"] == recipes["champion"]["candidate"]["program_sha256"]
    backend._prepare_human_final_matching(recipes)
    assert len(backend.human_matched_reads) == 20
    fixed = backend._review_memory_runtime(recipes[FIXED], rows[0], "QUAL")
    evolved = backend._review_memory_runtime(recipes["champion"], rows[0], "QUAL")
    assert fixed["matched_read"]["arm"] == "F"
    assert evolved["matched_read"]["arm"] == "E"
    assert "matched_reads" not in fixed and "matched_reads" not in evolved
    assert backend._review_memory_runtime(recipes[EMPTY], rows[0], "QUAL")["matched_read"] is None


def test_champion_equal_to_fixed_seed_keeps_comparison_arm_and_identical_input_evidence(tmp_path, forbidden_legacy):
    backend, recipes, rows, encoder = backend_fixture(tmp_path)
    # A search without a better child legitimately returns the exact seed
    # candidate, including its candidate_id and frozen role snapshots.
    recipes["champion"]["candidate"] = recipes[FIXED]["candidate"]
    table = read_json(backend._prepare_human_final_matching(recipes))
    assert len(backend.human_matched_reads) == 20
    assert all(read_json(ref["path"])["match"]["identical_input"] for ref in table["pairs"])
    assert any(read_json(ref["path"])["match"]["effective_nonzero_pair"] for ref in table["pairs"])
    paper = Paper.from_dict(read_json(rows[0]["paper"]["path"]))
    s2, intervention = backend._s2("sealed_test")
    for key, arm in ((FIXED, "F"), ("champion", "E")):
        recipe = recipes[key]
        candidate = recipe["candidate"]
        runtime = backend._review_memory_runtime(recipe, rows[0], "QUAL")
        assert runtime["matched_read"]["arm"] == arm
        prepared = prepare_review_invocation(paper=paper, role="QUAL",
            program_path=candidate["program"]["path"],
            snapshot_path=backend.frozen_snapshots[candidate["candidate_id"]]["QUAL"]["path"],
            completion_client=NoCompletion(), frozen_s2_path=s2, s2_intervention=intervention,
            embedding_client=encoder, embedding_identity={"compute_identity": encoder.human_compute_identity},
            require_bubblewrap=False, memory_enabled=True, memory_runtime=runtime)
        assert prepared.retrieval_provenance["human_matching"]["arm"] == arm
        assert value_sha256(prepared.messages) == runtime["matched_read"]["record"]["arms"][arm]["matched_messages_sha256"]
