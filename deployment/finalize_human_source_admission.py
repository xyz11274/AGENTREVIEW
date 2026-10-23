"""Materialize separately reviewed formal human source corpora.

This command does not make family judgments. It consumes the explicit review
ledger, checks its exact screening/source identities, retains all admissible
Reviewer bodies, and invokes the normal host corpus verifier. No model calls.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.data import canonical_title
from agentreview.research_v2.human_review_source import (
    _asset_metadata, evaluation_identity_sha256, extract_fields, make_corpus,
    source_from_record, verify_corpus,
)
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


def binding(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": file_sha256(path)}


def checked(binding_value):
    if (not isinstance(binding_value, dict) or set(binding_value) != {"path", "sha256"}
            or file_sha256(binding_value["path"]) != binding_value["sha256"]):
        raise ValueError("Reviewed supporting bytes changed")
    return read_json(binding_value["path"])


def finalize(*, screening, review_ledger, output_root, evaluation_root):
    screening, review_ledger = map(Path, (screening, review_ledger))
    root, evaluation_root = Path(output_root).resolve(), Path(evaluation_root).resolve()
    if root.exists():
        raise ValueError("Formal admission requires a new output directory")
    screen, ledger = read_json(screening), read_json(review_ledger)
    samples = checked(screen["source_samples"])
    if (ledger.get("protocol") != "human-source-documented-review-v1"
            or ledger.get("screening") != binding(screening)
            or ledger.get("test_only") is not False
            or not isinstance(ledger.get("reviewer"), str) or not ledger["reviewer"].strip()):
        raise ValueError("Exact non-test documented review ledger required")
    by_id = {row["source"]["paper_id"]: row for row in screen["sources"]}
    selected = {row["paper_id"]: row for rows in samples["cohorts"].values() for row in rows}
    reviews = {row["paper_id"]: row for row in ledger.get("records", [])}
    if len(reviews) != 165 or set(reviews) != set(selected) or set(by_id) != set(selected):
        raise ValueError("Documented review must cover every selected source exactly")
    for pid, review in reviews.items():
        if (review.get("status") != "passed" or not review.get("rationale")
                or review.get("screened_source_sha256") != value_sha256(by_id[pid])
                or review.get("unresolved") != [] or review.get("conflicts") != []):
            raise ValueError("Unresolved/unreviewed sources cannot be admitted")
    for sidecar in ledger.get("supporting_evidence", []):
        checked(sidecar)
    if (ledger.get("source_cohorts_family_disjoint") is not True
            or ledger.get("evaluation_subsets_family_disjoint") is not True):
        raise ValueError("Cohort and evaluation family boundaries need documented review")
    evaluation = {split: read_json(evaluation_root / split / "manifest.json")["records"]
                  for split in ("static", "rotating", "sealed_test")}
    evaluation_refs = {split: binding(evaluation_root / split / "manifest.json") for split in evaluation}
    evaluation_hash = evaluation_identity_sha256(evaluation)
    if ledger.get("evaluation_identity_sha256") != evaluation_hash:
        raise ValueError("Review ledger belongs to another actual evaluation cohort")
    protected_ids = {row["paper_id"] for rows in evaluation.values() for row in rows}
    if protected_ids & set(selected):
        raise ValueError("Evaluation identities overlap source corpus")
    raw_train = Path(screen["raw_bindings"]["train.jsonl"]["path"])
    wanted = set(selected)
    for row in selected.values(): wanted.update(row["known_component_paper_ids"])
    records, raw_digest = {}, hashlib.sha256()
    with raw_train.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            raw_digest.update(raw)
            record = json.loads(raw)
            if record.get("id") in wanted: records[record["id"]] = (record, line)
    if raw_digest.hexdigest() != screen["raw_bindings"]["train.jsonl"]["sha256"]:
        raise ValueError("Raw train changed after documented review")
    if set(records) != wanted:
        # Known local version IDs may live in raw test. Still never import its
        # reviews: these records are identity evidence only.
        raw_test = Path(screen["raw_bindings"]["test.jsonl"]["path"])
        test_digest = hashlib.sha256()
        with raw_test.open("rb") as stream:
            for line, raw in enumerate(stream, 1):
                test_digest.update(raw)
                record = json.loads(raw)
                if record.get("id") in wanted - set(records): records[record["id"]] = (record, None)
        if test_digest.hexdigest() != screen["raw_bindings"]["test.jsonl"]["sha256"]:
            raise ValueError("Raw test identity evidence changed")
    if set(records) != wanted:
        raise ValueError("Known version identity lacks raw evidence")
    family_bindings, receipt_by_id = {}, {}
    for pid, row in sorted(selected.items()):
        record, line = records[pid]
        projected = by_id[pid]["source"]
        if line != row["line"] or value_sha256(record) != projected["raw_locator"]["record_sha256"]:
            raise ValueError("Source locator differs from reviewed exact raw record")
        versions = sorted(row["known_component_paper_ids"])
        version_evidence = []
        for vid in versions:
            other, _ = records[vid]
            title = other.get("content", {}).get("title")
            while isinstance(title, dict) and set(title) == {"value"}: title = title["value"]
            same_title = canonical_title(title) == canonical_title(projected["title"])
            same_asset = any(record.get(k) and record.get(k) == other.get(k) for k in ("PDF_path", "MD_path"))
            if not (same_title or same_asset):
                raise ValueError("Known proxy version needs actual equal title or paper asset evidence")
            version_evidence.append({"paper_id": vid, "title": title,
                                     "record_sha256": value_sha256(other),
                                     "same_canonical_title": same_title, "same_asset": same_asset})
        family = "documented-work-" + value_sha256(versions)
        identity = {"paper_id": pid, "title": projected["title"], "work_family": family,
                    "version_ids": versions, "raw_path": str(raw_train.resolve()),
                    "raw_sha256": raw_digest.hexdigest(), "raw_line": line,
                    "record_sha256": value_sha256(record), "asset_status": _asset_metadata(record)}
        support_path = root / "review-support" / (pid + ".json")
        atomic_write_json(support_path, {
            "protocol": "human-family-documented-support-v1", "test_only": False,
            "reviewer": ledger["reviewer"], "reviewer_kind": ledger["reviewer_kind"],
            "source_review": reviews[pid], "source_screening": by_id[pid],
            "observed_version_evidence": version_evidence,
            "screening": binding(screening), "review_ledger": binding(review_ledger),
            "broader_protected_scope": "All1600 historical/current evaluation IDs; actual experiment35 is a subset",
            "claim_boundary": "A documented bounded source-family determination, not an official OpenReview family attestation or proof about all possible publications. Official reviewer note IDs remain explicitly missing.",
        }, reject_symlink=True)
        family_path = root / "family-receipts" / (pid + ".evidence.json")
        atomic_write_json(family_path, {
            "protocol": "human-family-evidence-v2", "status": "complete", "test_only": False,
            "unresolved": [], "conflicts": [], "source_identity": identity,
            "evaluation_identity_sha256": evaluation_hash, "protected_evaluation": evaluation_refs,
            "family_resolution": {"status": "verified", "method": "documented_manual_review",
                                  "reviewer": ledger["reviewer"], "evidence": [binding(support_path)]},
        }, reject_symlink=True)
        family_bindings[pid] = binding(family_path)
        receipt_by_id[pid] = {
            "protocol": "human-family-admission-v1", "status": "passed", "test_only": False,
            "paper_id": pid, "family_id": family, "version_ids": versions,
            "unresolved": [], "conflicts": [], "evidence": [binding(family_path)],
            "evaluation_identity_sha256": evaluation_hash,
        }
    corpora, counts = {}, {}
    for cohort, cohort_rows in samples["cohorts"].items():
        sources = []
        for row in cohort_rows:
            record, line = records[row["paper_id"]]
            for ti, thread in enumerate(record.get("reviews", [])):
                for mi, message in enumerate(thread):
                    if not (isinstance(message, list) and len(message) == 2 and message[0] == "Reviewer"
                            and isinstance(message[1], dict) and "scores" in message[1]): continue
                    try: extract_fields(message)
                    except ValueError: continue
                    sources.append(source_from_record(record, provenance={"path": str(raw_train.resolve()),
                                                    "sha256": raw_digest.hexdigest(), "line": line},
                                                      thread=ti, message=mi,
                                                      family_receipt=receipt_by_id[row["paper_id"]]))
        receipt = {"protocol": "human-corpus-admission-v1", "status": "passed", "test_only": False,
                   "unresolved": [], "conflicts": [], "evaluation_identity_sha256": evaluation_hash,
                   "source_ids_sha256": value_sha256(sorted(source["source_id"] for source in sources)),
                   "evidence": [family_bindings[row["paper_id"]] for row in cohort_rows]}
        corpus = make_corpus(sources, admission_receipt=receipt)
        corpus_path = root / ("acceptance-40-corpus.json" if cohort == "offline_acceptance_40" else "build-125-corpus.json")
        atomic_write_json(corpus_path, corpus, reject_symlink=True)
        verified = verify_corpus(corpus)
        corpora[cohort] = {**binding(corpus_path), "corpus_id": corpus["corpus_id"],
                           "verification_report": dict(verified.validation_report)}
        counts[cohort] = {"papers": len(cohort_rows), "reviews": len(sources),
                          "source_characters": sum(len(text) for source in sources for text in source["fields"].values())}
        atomic_write_json(root / (cohort + "-formal-list.json"), {
            "protocol": "human-formal-source-list-v1", "status": "admitted", "admitted": True,
            "test_only": False, "cohort": cohort, "corpus": corpora[cohort],
            "sampling": screen["source_samples"], "review_ledger": binding(review_ledger),
            "records": [{**row, "admitted": True, "family_audit_status": "documented_review_passed",
                         "family_receipt": receipt_by_id[row["paper_id"]]} for row in cohort_rows],
        }, reject_symlink=True)
    result = {"protocol": "human-formal-source-admission-receipt-v1", "status": "source_admission_passed",
              "admitted": True, "test_only": False, "formal_experiment_ready": False,
              "counts": counts, "corpora": corpora, "evaluation_identity_sha256": evaluation_hash,
              "evaluation_manifests": evaluation_refs, "broader_evaluation_unique_ids_protected": screen["evaluation_unique_ids"],
              "review_ledger": binding(review_ledger), "calls": {"embedding": 0, "generative": 0, "coco": 0},
              "code": {"finalizer": binding(__file__), "source_validator": binding(REPO / "AgentReview/agentreview/research_v2/human_review_source.py")}}
    atomic_write_json(root / "source-admission-status.json", result, reject_symlink=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screening", type=Path, required=True)
    parser.add_argument("--review-ledger", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--evaluation-root", type=Path, default=REPO / "data/human-preflight-20261023")
    result = finalize(**vars(parser.parse_args()))
    print(json.dumps({"status": result["status"], "counts": result["counts"]}))


if __name__ == "__main__":
    main()
