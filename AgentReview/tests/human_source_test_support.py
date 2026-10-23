"""Explicit local raw/evidence fixtures; never real OpenReview admission."""
import json
from pathlib import Path
from unittest.mock import patch

from agentreview.research_v2.human_review_source import (
    _asset_metadata, evaluation_identity_sha256, make_corpus, source_from_record,
)
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


def formal_source_corpus(root, record, evaluation_paths, evaluation_hash=None):
    root = Path(root)
    raw = root / "train.jsonl"
    raw.write_text(json.dumps(record, ensure_ascii=False) + "\n")
    refs = {key: {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}
            for key, path in evaluation_paths.items() if key in {"static", "rotating", "sealed_test"}}
    splits = {key: read_json(ref["path"])["records"] for key, ref in refs.items()}
    evaluation_hash = evaluation_hash or evaluation_identity_sha256(splits)
    pid = record["id"]
    title = record.get("content", {}).get("title", "")
    if isinstance(title, dict):
        title = title["value"]
    identity = {"paper_id": pid, "title": title, "work_family": "family-" + pid,
                "version_ids": [pid]}
    resolution = atomic_write_json(root / "family-resolution-support.json", {
        "test_only": False, "kind": "documented_fixture_identity_review",
        "paper_id": pid, "reviewed_evaluation_ids": {key: [row["paper_id"] for row in rows]
                                                       for key, rows in splits.items()}}, immutable=False)
    evidence_path = atomic_write_json(root / "human-family-evidence.json", {
        "protocol": "human-family-evidence-v2", "status": "complete", "test_only": False,
        "evaluation_identity_sha256": evaluation_hash, "unresolved": [], "conflicts": [],
        "protected_evaluation": refs,
        "source_identity": {**identity, "raw_path": str(raw.resolve()), "raw_sha256": file_sha256(raw),
                            "raw_line": 1, "record_sha256": value_sha256(record),
                            "asset_status": _asset_metadata(record)},
        "family_resolution": {"status": "verified", "method": "documented_manual_review",
                              "reviewer": "offline-unit-test-only",
                              "evidence": [{"path": str(resolution), "sha256": file_sha256(resolution)}]},
    }, immutable=False)
    bindings = [{"path": str(evidence_path), "sha256": file_sha256(evidence_path)}]
    family = {"protocol": "human-family-admission-v1", "status": "passed", "test_only": False,
              "paper_id": pid, "family_id": identity["work_family"], "version_ids": [pid],
              "evaluation_identity_sha256": evaluation_hash, "unresolved": [], "conflicts": [], "evidence": bindings}
    source = source_from_record(record, provenance={"path": str(raw), "sha256": file_sha256(raw), "line": 1},
                                thread=0, message=0, family_receipt=family)
    receipt = {"protocol": "human-corpus-admission-v1", "status": "passed", "test_only": False,
               "evaluation_identity_sha256": evaluation_hash, "unresolved": [], "conflicts": [], "evidence": bindings,
               "source_ids_sha256": value_sha256([source["source_id"]])}
    with patch("agentreview.research_v2.human_review_source.TRUSTED_RAW_TRAIN_PATH", raw):
        corpus = make_corpus([source], admission_receipt=receipt)
    return source, corpus, raw


def evaluation_fixture_paths(root):
    paths = {}
    for split in ("static", "rotating", "sealed_test"):
        pid = "evaluation-" + split
        path = atomic_write_json(Path(root) / (split + ".json"), {"records": [{
            "paper_id": pid, "title": "Unrelated evaluation " + split,
            "work_family": "family-" + pid, "version_ids": [pid],
            "content_sha256": value_sha256(pid), "normalized_content_sha256": value_sha256(pid + "-normalized"),
        }]}, immutable=False)
        paths[split] = path
    return paths


def configure_formal_human_fixture(fixture, *, preserve_build_assets=True):
    """Install an explicit human source into a generic protocol test fixture."""
    from agentreview.research_v2.experiment_protocol import pending_human_experiment_template
    from agentreview.research_v2.human_organization import SEED_PATH
    f = fixture
    record = {"id": "build-paper", "content": {"title": "build Study"}, "conference": "ICLR_2020",
              "reviews": [[["Reviewer", {"scores": {}, "value": {"review": "Exact fixture human original."}}]]]}
    source, corpus, raw = formal_source_corpus(f.root, record, f.manifest_paths)
    raw_patch = patch("agentreview.research_v2.human_review_source.TRUSTED_RAW_TRAIN_PATH", raw)
    raw_patch.start()
    f.addCleanup(raw_patch.stop)
    corpus_path = atomic_write_json(f.root / "human-corpus.json", corpus, immutable=False)
    template = pending_human_experiment_template()
    f.config["memory_source"] = template["memory_source"]
    f.config["memory_source"]["corpus"] = f.ref(corpus_path)
    f.config["initial_memory_programs"] = {"human-rule-field-paragraph-v1": f.ref(SEED_PATH)}
    f.config["non_memory_conditions"]["review_policy_program"] = f.ref(SEED_PATH)
    f.config["generation"] = {"paper_context_max_chars": None, "memory_build_llm_calls": 0,
                              "memory_read_llm_calls": 0, "memory_query_mode": "deterministic"}
    f.config["evolution"].update(mutable_scope="organize", organize_scope="single_review")
    f.config["output_budgets"] = {"specialist": f.config["model"]["max_output_tokens"], "meta": f.config["model"]["max_output_tokens"], "reflection": f.config["model"]["max_output_tokens"]}
    f.config["human_comparison"] = template["human_comparison"]
    f.config["human_comparison"]["output_tokens"] = f.config["model"]["max_output_tokens"]
    f.config["embedding"]["human_compute_identity"] = {
        "model_id": "fixture", "model_revision": "fixed", "tokenizer_sha256": "a" * 64,
        "input_format": "exact-utf8", "pooling": "last_token", "normalize": True,
        "dtype": "float32", "lane": "cpu", "runtime": {"fixture": "v1"},
        "attention": "eager", "batch_size": 1, "max_length": 2048,
        "input_contract": "complete-input-no-truncation-v2"}
    if not preserve_build_assets:
        atomic_write_json(f.manifest_paths["build"], {"protocol": "shared-memory-split-v1", "split": "build",
                          "records": [{**source["paper_identity"], "source_partition": "build", "assets": {}}]}, immutable=False)
    install_token_calibration_fixture(f)
    return corpus


def install_token_calibration_fixture(f):
    """Synthetic capture-shaped unit input, never a real-model acceptance receipt."""
    from agentreview.research_v2.config import ModelConfig
    from agentreview.research_v2.token_accounting import count_chat_tokens, tokenizer_identity
    model = ModelConfig(**f.config["model"])
    cases = []
    for purpose, text in (("empty_memory", "Synthetic calibration paper."),
                          ("max_memory", "Synthetic calibration memory. "*100),
                          ("long_paper", "Synthetic calibration long paper. "*300)):
        messages = [{"role":"user", "content":text}]
        request = atomic_write_json(f.root/(purpose+"-unit-request.json"), {
            "test_only":False, "data_scope":"synthetic_non_evaluation", "messages":messages, "max_tokens":1}, immutable=False)
        response = atomic_write_json(f.root/(purpose+"-unit-response.json"), {
            "test_only":False, "id":"unit-capture-shaped-fixture-"+purpose, "model":model.response_model,
            "usage":{"prompt_tokens":count_chat_tokens(messages,model)["input_tokens"]},
            "choices":[{"finish_reason":"stop"}]}, immutable=False)
        cases.append({"purpose":purpose,"request":f.ref(request),"response":f.ref(response)})
    report=atomic_write_json(f.root/"unit-calibration-input.json", {
        "protocol":"human-token-accounting-calibration-v1", "status":"verified", "test_only":False,
        "model_identity":model.identity(),"encoder_identity":tokenizer_identity(),"cases":cases}, immutable=False)
    f.config["token_accounting_admission"]=f.ref(report)


def refresh_human_evaluation_bindings(fixture):
    """Rebind fixture evidence before testing a changed protocol gate.

    This helper deliberately does not validate; failing mutations are asserted
    by the production loader, never admitted by a test-side validation bypass.
    """
    f = fixture
    ref = f.config.get("memory_source", {}).get("corpus")
    if not isinstance(ref, dict) or not Path(ref.get("path", "")).is_file():
        return
    corpus_path = Path(ref["path"])
    corpus = read_json(corpus_path)
    splits = {key: read_json(path)["records"] for key, path in f.manifest_paths.items()
              if key in {"static", "rotating", "sealed_test"}}
    evaluation_hash = evaluation_identity_sha256(splits)
    bindings = {key: f.ref(path) for key, path in f.manifest_paths.items() if key in splits}
    evidence_paths = {binding["path"] for source in corpus["sources"] for binding in source["family_receipt"]["evidence"]}
    for path in evidence_paths:
        document = read_json(path)
        document["evaluation_identity_sha256"] = evaluation_hash
        document["protected_evaluation"] = bindings
        atomic_write_json(path, document, immutable=False)
    for source in corpus["sources"]:
        family = source["family_receipt"]
        family["evaluation_identity_sha256"] = evaluation_hash
        for binding in family["evidence"]:
            binding["sha256"] = file_sha256(binding["path"])
        source["source_sha256"] = value_sha256({k: v for k, v in source.items() if k != "source_sha256"})
    admission = corpus["admission_receipt"]
    admission["evaluation_identity_sha256"] = evaluation_hash
    for binding in admission["evidence"]:
        binding["sha256"] = file_sha256(binding["path"])
    corpus["corpus_id"] = value_sha256({k: v for k, v in corpus.items() if k != "corpus_id"})
    atomic_write_json(corpus_path, corpus, immutable=False)
    f.config["memory_source"]["corpus"] = f.ref(corpus_path)
