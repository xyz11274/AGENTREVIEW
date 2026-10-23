"""Real-original contract rehearsal and build sizing, without any model calls.

Pending samples are *not* promoted to a formal corpus. Their exact raw texts are
placed in a deliberately fixture-only shadow for sandbox/reader checks. Both
source and encoder substitute status travel into every persisted receipt.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import Counter
from pathlib import Path
import sys
import time
import tempfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.constants import ROLES
from agentreview.research_v2.human_memory import token_tools
from agentreview.research_v2.human_memory_runtime import (
    DEFAULT_READER_CONFIG, HumanMemoryReader, materialize_human_snapshot,
    restore_human_snapshot, render_fragments,
)
from agentreview.research_v2.human_organization import (
    SEED_ID, SEED_PATH, organize_source, require_nonempty_memory,
)
from agentreview.research_v2.human_review_source import (
    extract_fields, make_corpus, source_from_record, text_sha256,
)
from agentreview.research_v2.human_sampling import ACCEPTANCE, BUILD
from agentreview.research_v2.human_token_matching import match_human_memory_tokens
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256
from agentreview.research_v2.token_accounting import count_chat_tokens


class ExplicitOfflineEncoder:
    """Deterministic test double; never imported by production client creation."""
    def __init__(self):
        self.calls = []
        self.human_compute_identity = {
            "model_id": "TEST_ONLY_preflight_hash_encoder", "model_revision": "v1",
            "tokenizer_sha256": "f" * 64, "input_format": "exact-utf8",
            "pooling": "TEST_ONLY_hash_bytes", "normalize": True, "dtype": "float64",
            "lane": "cpu-offline-fixture", "runtime": {"fixture": "v1"},
            "offline_fixture": True,
        }

    def audit_token_lengths(self, texts):
        # Deliberately a *test* capacity contract, not a real model tokenizer.
        n = max((2 * len(text) for text in texts), default=0)
        return {"max_token_count_before_truncation": n, "max_length": 1048576,
                "truncated_count": int(n > 1048576)}

    def embed(self, texts):
        self.calls.extend(texts)
        return [[1.0 + byte / 255 for byte in hashlib.sha256(text.encode()).digest()[:4]]
                for text in texts]


def immutable_ref(path):
    return {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}


def load_pending_originals(samples_path, raw_path):
    """Verify the whole raw byte digest and every selected record before use."""
    samples = read_json(samples_path)
    if samples.get("admitted") is not False or samples.get("status") != "family_audit_pending":
        raise ValueError("This rehearsal accepts explicitly pending samples only")
    rows = [row for cohort in samples["cohorts"].values() for row in cohort]
    selected = {row["line"]: row for row in rows}
    if len(selected) != len(rows):
        raise ValueError("Pending sample records repeat a raw line")
    records, digest = {}, hashlib.sha256()
    with Path(raw_path).open("rb") as stream:
        for line_number, raw in enumerate(stream, 1):
            digest.update(raw)
            if line_number not in selected:
                continue
            row, record = selected[line_number], json.loads(raw)
            if (record.get("id") != row["paper_id"] or value_sha256(record)
                    != row["observed_features"]["record_sha256"]):
                raise ValueError("Selected raw record identity changed")
            records[row["paper_id"]] = (line_number, record)
    if digest.hexdigest() != samples["raw_source_sha256"] or len(records) != len(rows):
        raise ValueError("Raw train digest or selected record coverage differs")
    return samples, records


def shadow_sources(rows, records, *, raw_path, raw_sha256):
    """Fixture identity is required even though all body strings are real originals."""
    sources = []
    for row in rows:
        line, record = records[row["paper_id"]]
        count = 0
        family = {"protocol": "human-family-admission-v1", "status": "offline_fixture",
                  "test_only": True, "paper_id": row["paper_id"],
                  "family_id": "UNRESOLVED_TEST_SHADOW-" + row["known_family_key"],
                  "evaluation_identity_sha256": "e" * 64, "unresolved": [], "conflicts": []}
        for ti, thread in enumerate(record.get("reviews", [])):
            for mi, message in enumerate(thread):
                if not (isinstance(message, list) and len(message) == 2
                        and message[0] == "Reviewer" and isinstance(message[1], dict)
                        and "scores" in message[1]):
                    continue
                try:
                    extract_fields(message)
                except ValueError:
                    continue
                count += 1
                sources.append(source_from_record(record,
                    provenance={"path": str(Path(raw_path).resolve()), "sha256": raw_sha256, "line": line},
                    thread=ti, message=mi, family_receipt=family, allow_offline_fixture=True))
        if count != row["observed_features"]["eligible_review_count"]:
            raise ValueError("The pending review count changed")
    return sources


def shadow_corpus(sources):
    return make_corpus(sources, status="offline_fixture", allow_offline_fixture=True,
        admission_receipt={"protocol": "human-corpus-admission-v1", "status": "offline_fixture",
            "test_only": True, "evaluation_identity_sha256": sources[0]["family_receipt"]["evaluation_identity_sha256"],
            "source_ids_sha256": value_sha256(sorted(source["source_id"] for source in sources)),
            "unresolved": [], "conflicts": []})


def plan_statistics(sources, items, counter):
    unique = {item["text"].encode("utf-8") for item in items}
    return {"papers": len({s["paper_id"] for s in sources}), "reviews": len(sources),
            "validated_spans": len(items), "unique_embedding_inputs_S": len(unique),
            "embedding_input_format": "exact original text UTF-8; no role prefix",
            "source_codepoints": sum(len(t) for s in sources for t in s["fields"].values()),
            "source_utf8_bytes": sum(len(t.encode()) for s in sources for t in s["fields"].values()),
            "span_text_codepoints": sum(len(item["text"]) for item in items),
            "span_text_local_tokens": sum(counter(item["text"]) for item in items),
            "unique_input_utf8_bytes": sum(map(len, unique)),
            "unique_input_local_tokens": sum(counter(t.decode()) for t in unique),
            "max_span_codepoints": max(len(item["text"]) for item in items),
            "max_span_local_tokens": max(counter(item["text"]) for item in items),
            "token_counts_are_real_embedding_tokens": False,
            "real_embedding_requests": 0,
            "cold_embedding_text_encodings_for_this_fixed_plan": len(unique),
            "future_evolution_input_count": "unknown until each new organize plan is materialized",
            "coverage": require_nonempty_memory(sources, items, fixed_baseline=True)}


def _assert_fragment_originals(result, source_by_id):
    for fragment in result["fragments"]:
        original = source_by_id[fragment["source_id"]]["fields"][fragment["field"]]
        if fragment["text"] != original[fragment["start"]:fragment["end"]]:
            raise AssertionError("Reader returned text outside the frozen original span")


def text_acceptance(corpus, items, root, counter, tokenizer):
    """One bounded read per source paper, rotating through all five host roles."""
    started = time.monotonic()
    encoder = ExplicitOfflineEncoder()
    # Runtime authentication keys and per-input locks never become repository artifacts.
    cache_root = Path(tempfile.mkdtemp(prefix="agentreview-TEST_ONLY-preflight-vectors-"))
    identity = {"compute_identity": encoder.human_compute_identity}
    snapshot = materialize_human_snapshot(corpus=corpus, items=items,
        program_identity={"program_sha256": file_sha256(SEED_PATH), "program_version": "TEST_ONLY_preflight_seed"},
        embedding_client=encoder, embedding_identity=identity,
        token_counter=counter, tokenizer_identity=tokenizer, reader_config=DEFAULT_READER_CONFIG,
        vector_cache_root=cache_root, output_path=root / "TEST_ONLY_snapshot.json",
        allow_offline_fixture=True)
    restored = restore_human_snapshot(root / "TEST_ONLY_snapshot.json", corpus=corpus,
        expected_identity={"snapshot_id": snapshot["snapshot_id"]}, allow_offline_fixture=True)
    if snapshot != restored:
        raise AssertionError("Snapshot restore changed exact source contents")
    source_by_id = {s["source_id"]: s for s in corpus["sources"]}
    papers = sorted({s["paper_id"] for s in corpus["sources"]})
    read_started = time.monotonic()
    reads, checks = [], []
    first_reader = first_hit = None
    for index, source_paper_id in enumerate(papers):
        role = ROLES[index % len(ROLES)]
        synthetic_current_id = "SYNTHETIC_PREFLIGHT_" + str(index)
        reader = HumanMemoryReader(snapshot=restored, corpus=corpus, role=role,
            current_paper_id=synthetic_current_id, embedding_client=encoder,
            embedding_identity=identity, token_counter=counter,
            vector_cache_root=cache_root, allow_offline_fixture=True)
        result = reader.read("Non evaluation synthetic check of experiment evidence " + str(index))
        _assert_fragment_originals(result, source_by_id)
        if counter(result["text"]) > 2048 or result["provenance"]["adjacent_tokens"] > 512:
            raise AssertionError("Reader exceeded the fixed memory/neighbor limits")
        reads.append({"source_paper_id": source_paper_id, "role": role,
                      "synthetic_current_paper_id": synthetic_current_id,
                      "source_contract_scope": "all reviews of this source paper were organized and source checked",
                      "read_contract_scope": "full fixed reader read(top20), including adjacency and render; no semantic recall assertion",
                      "read": result})
        try:
            reader.query("Repeated query must fail")
        except ValueError:
            pass
        else:
            raise AssertionError("A second query was accepted")
    # A fresh isolated reader creates opaque handles, never candidate-owned state.
    def fresh(role="QUAL", paper="SYNTHETIC_BOUNDARY"):
        return HumanMemoryReader(snapshot=snapshot, corpus=corpus, role=role, current_paper_id=paper,
            embedding_client=encoder, embedding_identity=identity, token_counter=counter,
            allow_offline_fixture=True)
    first_reader = fresh()
    hits = first_reader.query("Synthetic handle-boundary query")
    if hits:
        first_hit = hits[0]["handle"]
        for name, other in (("cross_role", fresh("CLAR")), ("cross_paper", fresh(paper="SYNTHETIC_OTHER")),
                            ("expired_session", fresh())):
            try:
                other.expand_hit(first_hit)
            except ValueError:
                checks.append({"check": name, "status": "rejected"})
            else:
                raise AssertionError("Foreign or expired handle was accepted")
        entry = first_reader.expand_hit(first_hit)
        try:
            first_reader.expand_hit(entry["handle"])
        except ValueError:
            checks.append({"check": "recursive_adjacency", "status": "rejected"})
        else:
            raise AssertionError("An expanded entry became a new anchor")
    altered = copy.deepcopy(snapshot)
    altered["items"][0]["text"] += "MUTATION"
    try:
        restore_human_snapshot(altered, corpus=corpus, allow_offline_fixture=True)
    except ValueError:
        checks.append({"check": "altered_snapshot", "status": "rejected"})
    else:
        raise AssertionError("Altered snapshot was restored")
    return {"protocol": "human-real-original-shadow-acceptance-v1", "status": "provisional_text_contract_passed",
            "formal_40_acceptance": False, "source_family_admission": "pending",
            "original_text": "actual frozen raw train strings", "embedding": "TEST_ONLY_OFFLINE_ENCODER",
            "real_embedding_requests": 0, "generative_requests": 0,
            "source_papers": len(papers), "source_reviews": len(corpus["sources"]),
            "test_cache_location": "ephemeral directory outside repository; authentication keys not published",
            "seconds_total": time.monotonic() - started,
            "seconds_reads_and_boundary_checks": time.monotonic() - read_started,
            "snapshot_id": snapshot["snapshot_id"], "test_encoder_input_count": len(encoder.calls),
            "role_index_counts": {role: len(snapshot["roles"][role]) for role in ROLES},
            "read_results": reads, "negative_boundary_checks": checks,
            "not_evidence_for": ["formal source admission", "real embedding", "semantic retrieval quality",
                                  "prompt injection resistance", "review or CoCo quality"]}


def synthetic_matching(root, counter):
    """Production matcher and real local BPE, with no evaluation-paper material."""
    model = ModelConfig(max_model_len=65536, max_output_tokens=512, enable_thinking=False)
    count_chat = lambda messages: count_chat_tokens(messages, model)["input_tokens"]
    def read(text, source):
        fragments = [] if not text else [{"source_id": source, "paper_id": "SYNTHETIC_SOURCE",
            "field": "value.review", "start": 0, "end": len(text), "text": text,
            "text_sha256": text_sha256(text)}]
        return {"text": render_fragments(fragments), "fragments": fragments,
                "provenance": {"data_scope": "synthetic_non_evaluation"}}
    cases = [
        ("identical", "Check experimental evidence.", "Check experimental evidence."),
        ("different_suggestions", "Check the ablation and data split.", "Check uncertainty and evidence."),
        ("one_empty", "", "Check the comparison."),
        ("both_empty", "", ""),
        ("unicode", "核对当前论文的实验与证据。" * 12, "检查假设是否有论文中的支持。" * 10),
        ("long_unequal", "Synthetic experimental guidance, conditional and evidence grounded. " * 80,
                           "Synthetic limitations guidance: verify assumptions. " * 60),
        ("bpe_boundaries", "token tokenization tokens. " * 20, "Tokenizer boundaries and literal prefixes. " * 20),
    ]
    records = []
    for index, (name, left, right) in enumerate(cases):
        # Same source label for identical case reflects a possible identical F/E input.
        lread, rread = read(left, "SYNTHETIC_REF"), read(right, "SYNTHETIC_REF")
        render = lambda memory: [{"role": "system", "content": "Synthetic single role preflight; ground claims in the current paper."},
            {"role": "user", "content": "SYNTHETIC NON EVALUATION PAPER\nMeasured evidence only.\n\n" + memory}]
        result = match_human_memory_tokens(lread, rread, render_messages=render,
            count_chat_tokens=count_chat, count_text_tokens=counter,
            model_context=model.max_model_len, output_tokens=model.max_output_tokens,
            memory_cap=2048, max_options=4096)
        path = atomic_write_json(root / "matching" / (str(index) + "-" + name + ".json"), result,
                                 reject_symlink=True)
        records.append({"case": name, "receipt": immutable_ref(path), "t": result["t"],
                        "zero_reason": result["zero_reason"], "identical_input": result["identical_input"],
                        "before_tokens": result["before"], "after_tokens": result["after"]})
    n = len(records)
    return {"protocol": "human-synthetic-matching-preflight-v1", "data_scope": "synthetic_non_evaluation",
            "model_calls": 0, "tokenizer": "pinned real local DeepSeek BPE; API calibration is a separate gate",
            "model_config_for_synthetic_local_only": model.protocol_config(), "cases": records,
            "pair_count": n, "nonzero_pairs": sum(r["t"] > 0 for r in records),
            "nonzero_rate": sum(r["t"] > 0 for r in records) / n,
            "identical_input_pairs": sum(r["identical_input"] for r in records),
            "identical_input_rate": sum(r["identical_input"] for r in records) / n,
            "effective_nonzero_nonidentical_pairs": sum(r["t"] > 0 and not r["identical_input"] for r in records),
            "zero_reasons": dict(Counter(r["zero_reason"] for r in records if r["t"] == 0)),
            "claim_boundary": "Synthetic boundary observations only; no final scores or real F/E quality comparison"}


def run(samples_path, raw_train, output_root):
    started = time.monotonic()
    root = Path(output_root).resolve()
    samples, records = load_pending_originals(samples_path, raw_train)
    counter, tokenizer = token_tools()
    reports = {}
    for purpose in (ACCEPTANCE, BUILD):
        sources = shadow_sources(samples["cohorts"][purpose], records,
            raw_path=raw_train, raw_sha256=samples["raw_source_sha256"])
        items = []
        for source in sources:
            items.extend(organize_source(source, require_bubblewrap=True,
                allow_offline_fixture=True, verify_determinism=True))
        report = plan_statistics(sources, items, counter)
        report.update(protocol="human-provisional-original-plan-v1", status="family_admission_pending",
            formal_corpus=False, original_text="actual frozen raw train strings",
            seed=SEED_ID, seed_program=immutable_ref(SEED_PATH), source_list=immutable_ref(samples_path),
            text_tokenizer=tokenizer, encoder_calls=0,
            plans=[{key: value for key, value in item.items() if key != "text"} for item in items],
            unique_inputs=[{"text_utf8_sha256": hashlib.sha256(raw).hexdigest(), "utf8_bytes": len(raw),
                            "local_text_tokens": counter(raw.decode())} for raw in sorted({item["text"].encode() for item in items})])
        path = atomic_write_json(root / (purpose + "-plan.json"), report, reject_symlink=True)
        reports[purpose] = {"plan": immutable_ref(path), **{k: report[k] for k in (
            "papers", "reviews", "validated_spans", "unique_embedding_inputs_S", "source_codepoints",
            "source_utf8_bytes", "unique_input_utf8_bytes", "unique_input_local_tokens", "max_span_local_tokens")}}
        if purpose == ACCEPTANCE:
            acceptance = text_acceptance(shadow_corpus(sources), items, root / "TEST_ONLY_40_text_contract", counter, tokenizer)
            acceptance_path = atomic_write_json(root / "real-original-40-text-contract.json", acceptance, reject_symlink=True)
            reports[purpose]["text_contract"] = immutable_ref(acceptance_path)
    matched = synthetic_matching(root, counter)
    matching_path = atomic_write_json(root / "synthetic-matching-summary.json", matched, reject_symlink=True)
    result = {"protocol": "human-preflight-offline-preparation-v1", "formal_admitted_papers": 0,
        "formal_40_acceptance": "blocked_on_source_family_admission",
        "provisional_real_original_contract": "passed_with_explicit_test_encoder",
        "real_embedding_requests": 0, "real_generations": 0, "review_generations": 0, "coco_requests": 0,
        "launcher": immutable_ref(__file__), "samples": immutable_ref(samples_path),
        "raw_train": {"path": str(Path(raw_train).resolve()), "sha256": samples["raw_source_sha256"]},
        "cohorts": reports, "synthetic_matching": immutable_ref(matching_path),
        "seconds": time.monotonic() - started,
        "recompute_required_after_formal_reselection": True,
        "budget_limitations": ["S is exact only for this pending fixed-rule plan, not future E candidates",
            "local DeepSeek text tokens are not embedding-model token counts", "API/embedding monetary price unknown"]}
    return atomic_write_json(root / "summary.json", result, reject_symlink=True)


def run_formal(acceptance_corpus_path, build_corpus_path, output_root):
    """Admitted exact texts with fixture-only encoding; never encode a formal index."""
    from agentreview.research_v2.human_review_source import load_verified_corpus
    from agentreview.research_v2.human_organization import validate_spans
    root = Path(output_root).resolve()
    started = time.monotonic()
    counter, tokenizer = token_tools()
    reports = {}
    for purpose, path in ((ACCEPTANCE, acceptance_corpus_path), (BUILD, build_corpus_path)):
        verified = load_verified_corpus(path)
        corpus = verified.as_dict()
        items = [item for source in corpus["sources"] for item in organize_source(
            source, require_bubblewrap=True, verify_determinism=True)]
        statistics = plan_statistics(corpus["sources"], items, counter)
        statistics.update(protocol="human-formal-original-plan-preparation-v1", formal_corpus=True,
            source_corpus=immutable_ref(path), corpus_id=corpus["corpus_id"], seed=SEED_ID,
            seed_program=immutable_ref(SEED_PATH), text_tokenizer=tokenizer,
            plans=[{k: v for k, v in item.items() if k != "text"} for item in items],
            unique_inputs=[{"text_utf8_sha256": hashlib.sha256(raw).hexdigest(), "utf8_bytes": len(raw),
                            "local_text_tokens": counter(raw.decode())} for raw in sorted({item["text"].encode() for item in items})])
        plan_path = atomic_write_json(root / (purpose + "-plan.json"), statistics, reject_symlink=True)
        reports[purpose] = {"plan": immutable_ref(plan_path), **{k: statistics[k] for k in (
            "papers", "reviews", "validated_spans", "unique_embedding_inputs_S", "source_codepoints",
            "source_utf8_bytes", "unique_input_utf8_bytes", "unique_input_local_tokens", "max_span_local_tokens")}}
        if purpose == ACCEPTANCE:
            # Production explicitly refuses a fake encoder for an admitted corpus.
            # Preserve that gate and make a separate, openly fixture-only shadow.
            shadow = copy.deepcopy(corpus["sources"])
            for source in shadow:
                source["provenance_status"] = "offline_fixture"
                source["family_receipt"] = {"protocol": "human-family-admission-v1", "status": "offline_fixture",
                    "test_only": True, "paper_id": source["paper_id"],
                    "family_id": source["paper_identity"]["work_family"],
                    "version_ids": source["paper_identity"]["version_ids"],
                    "evaluation_identity_sha256": source["family_receipt"]["evaluation_identity_sha256"],
                    "unresolved": [], "conflicts": []}
                source["source_sha256"] = value_sha256({k:v for k,v in source.items() if k != "source_sha256"})
            by_source = {}
            for item in items:
                by_source.setdefault(item["source_id"], []).append({k:item[k] for k in (
                    "source_id", "field", "start", "end", "target_roles", "group", "order")})
            shadow_items = [item for source in shadow for item in validate_spans(
                source, by_source[source["source_id"]], allow_offline_fixture=True)]
            acceptance = text_acceptance(shadow_corpus(shadow), shadow_items,
                root / "TEST_ONLY_40_text_contract", counter, tokenizer)
            acceptance.update(status="admitted_original_text_contract_passed_with_test_encoder",
                formal_40_acceptance="source_and_text_contract_passed_real_embedding_separate",
                source_family_admission="passed", source_corpus=immutable_ref(path),
                corpus_id=corpus["corpus_id"], fixture_shadow_corpus_id=shadow_corpus(shadow)["corpus_id"])
            acceptance_path = atomic_write_json(root / "admitted-original-40-text-contract.json", acceptance, reject_symlink=True)
            reports[purpose]["text_contract"] = immutable_ref(acceptance_path)
    matching = synthetic_matching(root, counter)
    matching_path = atomic_write_json(root / "synthetic-matching-summary.json", matching, reject_symlink=True)
    result = {"protocol": "human-admitted-preflight-offline-preparation-v1",
        "source_admission": "verified_by_production_loader", "test_encoder": "TEST_ONLY_OFFLINE_ENCODER",
        "real_embedding_requests": 0, "real_generations": 0, "review_generations": 0, "coco_requests": 0,
        "cohorts": reports, "synthetic_matching": immutable_ref(matching_path), "launcher": immutable_ref(__file__),
        "seconds_total": time.monotonic() - started}
    return atomic_write_json(root / "summary.json", result, reject_symlink=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--acceptance-corpus", type=Path)
    parser.add_argument("--build-corpus", type=Path)
    parser.add_argument("--raw-train", type=Path, default=Path("/data/xyj/shengao/OpenReview/train.jsonl"))
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    if args.acceptance_corpus and args.build_corpus and args.samples is None:
        print(run_formal(args.acceptance_corpus, args.build_corpus, args.output_root))
    elif args.samples and not args.acceptance_corpus and not args.build_corpus:
        print(run(args.samples, args.raw_train, args.output_root))
    else:
        parser.error("Supply either --samples or both formal corpus paths")


if __name__ == "__main__":
    main()
