"""Host-owned human build and role-reader adapters; no generative build client."""
from __future__ import annotations

from pathlib import Path

from .constants import ROLES
from .io import atomic_write_json, file_sha256, read_json, value_sha256
from .human_review_source import load_corpus
from .human_organization import organize_source, require_nonempty_memory
from .human_memory_runtime import materialize_human_snapshot, restore_human_snapshot, HumanMemoryReader

ROLE_PROTOCOL = "human-role-memory-v1"


def binding(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": file_sha256(path)}


def bound(ref):
    path = Path(ref["path"]).resolve()
    if file_sha256(path) != ref["sha256"]:
        raise ValueError("Human immutable artifact binding changed")
    return path


def token_tools():
    from .token_accounting import text_tokenizer, tokenizer_identity
    return (lambda text: len(text_tokenizer().encode(text, add_special_tokens=False).ids)), tokenizer_identity()


def build_human_memory(*, corpus_path, program_path, program_version, output_root,
                       embedding_client=None, embedding_identity=None, memory_enabled=True,
                       require_bubblewrap=True, allow_offline_fixture=False,
                       token_counter=None, tokenizer_identity=None, vector_cache_root=None,
                       fixed_baseline=False):
    """Always rerun organize; cache only exact, immutable embedding inputs."""
    corpus = load_corpus(corpus_path, allow_offline_fixture=allow_offline_fixture)
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    program = {"program_sha256": file_sha256(program_path), "program_version": program_version}
    bundle_ref = None
    report = {"protocol": "human-build-receipt-v1", "corpus_id": corpus["corpus_id"],
              "program_identity": program, "generative_body_requests": 0,
              "evidence_kind": "offline_validation" if allow_offline_fixture else "human_build",
              "memory_enabled": memory_enabled}
    if memory_enabled:
        items = []
        for source in corpus["sources"]:
            items.extend(organize_source(source, program_path,
                require_bubblewrap=require_bubblewrap, allow_offline_fixture=allow_offline_fixture))
        report["coverage"] = require_nonempty_memory(corpus["sources"], items, fixed_baseline=fixed_baseline)
        if token_counter is None:
            token_counter, tokenizer_identity = token_tools()
        bundle = materialize_human_snapshot(corpus=corpus, items=items, program_identity=program,
            embedding_client=embedding_client, embedding_identity=embedding_identity,
            token_counter=token_counter, tokenizer_identity=tokenizer_identity,
            vector_cache_root=vector_cache_root, output_path=root / "bundle.json",
            allow_offline_fixture=allow_offline_fixture)
        bundle_ref = binding(root / "bundle.json")
        report["snapshot_id"] = bundle["snapshot_id"]
        accounting = read_json(root / "bundle.encoding-receipt.json")
        report["embedding_accounting"] = accounting
    paths = {}
    for role in ROLES:
        value = {"snapshot_protocol": ROLE_PROTOCOL, "role": role,
                 "program_path": str(Path(program_path).resolve()), **program,
                 "seed_kind": "human-rule-field-paragraph-v1", "corpus": binding(corpus_path),
                 "corpus_id": corpus["corpus_id"], "bundle": bundle_ref,
                 "memory_enabled": memory_enabled, "offline_fixture": allow_offline_fixture,
                 "source_review_ids": [s["source_id"] for s in corpus["sources"]],
                 "source_evaluation_ids": [], "items": []}
        value["snapshot_id"] = value_sha256(value)
        paths[role] = atomic_write_json(root / f"{role}.json", value)
    receipt_path = atomic_write_json(root / "build-invocations" / f"{value_sha256(report)}.json", report)
    atomic_write_json(root / "build-receipt.json", {**report, "immutable_receipt": binding(receipt_path)}, immutable=False)
    return paths


def validate_role_snapshot(value):
    if (value.get("snapshot_protocol") != ROLE_PROTOCOL or value.get("role") not in ROLES
            or type(value.get("memory_enabled")) is not bool
            or value.get("snapshot_id") != value_sha256({k: v for k, v in value.items() if k != "snapshot_id"})):
        raise ValueError("Human role snapshot identity differs")
    if file_sha256(value["program_path"]) != value["program_sha256"]:
        raise ValueError("Human candidate program identity differs")
    bound(value["corpus"])
    if value["memory_enabled"]:
        bound(value["bundle"])
    elif value.get("bundle") is not None:
        raise ValueError("No-memory human identity cannot restore an index")
    return value


def retrieve_human_memory(*, paper, role, program_path, artifact, embedding_client,
                          embedding_identity, prepare_review_plan, s2_retrieval_pool,
                          s2_retrieval_pool_sha256, require_bubblewrap, memory_enabled,
                          memory_runtime=None):
    from agentreview.reviewer_runtime.sandbox import SandboxSession
    from agentreview.reviewer_runtime.toolkit import MemoryToolkit
    from .memory import deterministic_query, _serializable
    runtime = dict(memory_runtime or {})
    if artifact.get("offline_fixture") and runtime.get("allow_offline_fixture") is not True:
        raise ValueError("Offline fixture reader requires explicit test opt-in")
    if artifact["role"] != role or file_sha256(program_path) != artifact["program_sha256"]:
        raise ValueError("Human reader candidate/role mismatch")
    corpus = load_corpus(bound(artifact["corpus"]), allow_offline_fixture=artifact["offline_fixture"])
    if corpus["corpus_id"] != artifact["corpus_id"]:
        raise ValueError("Human role corpus changed")
    counter, tokenizer = token_tools()
    toolkit = MemoryToolkit(max_llm_calls_per_operation=0,
        s2_retrieval_pool=s2_retrieval_pool, s2_retrieval_pool_sha256=s2_retrieval_pool_sha256)
    before = toolkit.resource_snapshot()
    with SandboxSession(str(program_path), toolkit, require_bubblewrap=require_bubblewrap) as sandbox:
        program = sandbox.program_interface()
        query = deterministic_query(program, paper, role)
        read = {"text": "", "provenance": {"empty_reason": "memory_disabled"}}
        if memory_enabled and artifact["memory_enabled"]:
            bundle = restore_human_snapshot(bound(artifact["bundle"]), corpus=corpus,
                expected_identity={"program_identity": {"program_sha256": artifact["program_sha256"],
                    "program_version": artifact["program_version"]}},
                allow_offline_fixture=artifact["offline_fixture"])
            if bundle["binding"]["tokenizer_identity"] != tokenizer:
                raise ValueError("Human reader tokenizer differs from build")
            reader = HumanMemoryReader(snapshot=bundle, corpus=corpus, role=role,
                current_paper_id=paper.paper_id, embedding_client=embedding_client,
                embedding_identity=embedding_identity, token_counter=counter,
                vector_cache_root=runtime.get("human_vector_cache_root"),
                allow_offline_fixture=artifact["offline_fixture"])
            read = reader.read(query.query_text)
        context = read["text"]
        plan = None
        if prepare_review_plan:
            with toolkit.paper_scope(paper.paper_id):
                with toolkit.operation("review_plan", max_llm_calls=0,
                                       allowed_capabilities={"retrieve_current_s2"}):
                    plan = sandbox.plan_review(query, context)
        # No restore(), write(), candidate.read(), LLM or raw-corpus tool is called.
        logs = list(sandbox.logs)
    result = {"source_mode": "human", "query": _serializable(query), "context": context,
        "logs": logs, "human_read": read, "memory_contract": "human-exact-span-v1",
        "tokenizer": tokenizer, "budget_trace": [read["provenance"]],
        "snapshot_id": artifact["snapshot_id"], "program_version": artifact["program_version"],
        "program_sha256": artifact["program_sha256"], "seed_kind": artifact["seed_kind"],
        "memory_enabled": bool(context), "memory_runtime": {k: v for k, v in runtime.items() if k not in {"matched_read", "matched_reads"}},
        "instruction_response": "", "always_on_knowledge": ""}
    if prepare_review_plan:
        result.update(review_plan=plan, s2_trace=toolkit.s2_trace_snapshot(),
                      resources=toolkit.resource_delta(before))
    return result
