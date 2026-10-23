"""Offline provenance/scan-cost receipt, not a formal corpus admission.

Does not run an organizer, encoder, model, or effect evaluation. Originals and
earlier audit directories are read only; use a new output directory each time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.human_review_source import (
    FIELD_POLICY, _asset_metadata, _verify_raw_sources, extract_fields,
    source_from_record, make_corpus, verify_corpus, validate_corpus,
)
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


def audit(*, samples, previous_samples, raw_train, output_root):
    samples, previous_samples, raw_train = map(Path, (samples, previous_samples, raw_train))
    code_paths = {"audit_launcher": Path(__file__).resolve(),
                  "source_module": REPO / "AgentReview/agentreview/research_v2/human_review_source.py"}
    code_bindings = {key: {"path": str(path), "sha256": file_sha256(path)}
                     for key, path in code_paths.items()}
    current, previous = read_json(samples), read_json(previous_samples)
    if current.get("admitted") is not False or current.get("status") != "family_audit_pending":
        raise ValueError("This tool audits explicitly pending lists only")
    all_rows = [row for rows in current["cohorts"].values() for row in rows]
    by_line = {row["line"]: row for row in all_rows}
    if len(by_line) != len(all_rows):
        raise ValueError("Pending samples repeat a raw line")
    projections, selected = [], []
    raw_digest = hashlib.sha256()
    started = time.monotonic()
    with raw_train.open("rb") as stream:
        for line_number, raw in enumerate(stream, 1):
            raw_digest.update(raw)
            if line_number not in by_line:
                continue
            row = by_line[line_number]
            record = json.loads(raw)
            if record.get("id") != row["paper_id"] or value_sha256(record) != row["observed_features"]["record_sha256"]:
                raise ValueError("Pending sample locator/content changed")
            count = 0
            for ti, thread in enumerate(record.get("reviews", [])):
                for mi, message in enumerate(thread):
                    if not (isinstance(message, list) and len(message) == 2 and message[0] == "Reviewer"
                            and isinstance(message[1], dict) and "scores" in message[1]):
                        continue
                    try:
                        fields = extract_fields(message)
                    except ValueError:
                        continue
                    count += 1
                    projections.append({
                        "paper_id": row["paper_id"], "title": row["title"], "forum_id": record.get("forum"),
                        "venue_year": record.get("conference", ""), "original_message": message,
                        "field_policy": FIELD_POLICY, "field_order": list(fields),
                        "asset_status": _asset_metadata(record),
                        "provenance": {"path": str(raw_train.resolve()), "sha256": current["raw_source_sha256"],
                                       "line": line_number, "thread": ti, "message": mi,
                                       "record_sha256": value_sha256(record)},
                    })
            if count != row["observed_features"]["eligible_review_count"]:
                raise ValueError("Pending source review count changed")
            selected.append({"paper_id": row["paper_id"], "raw_line": line_number,
                             "eligible_reviews": count, "source_content_verified": True,
                             "family_admitted": False, "note_identity_status": "official_note_not_verified_in_export"})
    if raw_digest.hexdigest() != current["raw_source_sha256"] or len(selected) != len(all_rows):
        raise ValueError("Actual raw train bytes or selected records differ")
    projection_scan_seconds = time.monotonic() - started
    # Measure the former repeated raw-verification cost using actual originals.
    # This internal byte check deliberately does not confer family admission.
    measured_scans = [_verify_raw_sources(projections), _verify_raw_sources(projections)]
    # Verify zero-I/O reuse separately with an explicitly synthetic fixture.
    fixture = {"id": "TEST_ONLY_SYNTHETIC", "content": {"title": "Synthetic reuse timing"},
               "reviews": [[["Reviewer", {"scores": {}, "value": {"review": "TEST ONLY synthetic text."}}]]]}
    family = {"protocol": "human-family-admission-v1", "status": "offline_fixture", "test_only": True,
              "paper_id": fixture["id"], "family_id": "fixture-family", "evaluation_identity_sha256": "b" * 64,
              "unresolved": [], "conflicts": []}
    source = source_from_record(fixture, provenance={"path": "/fixture/train.jsonl", "sha256": "a" * 64, "line": 1},
                                thread=0, message=0, family_receipt=family, allow_offline_fixture=True)
    receipt = {"protocol": "human-corpus-admission-v1", "status": "offline_fixture", "test_only": True,
               "evaluation_identity_sha256": "b" * 64, "unresolved": [], "conflicts": [],
               "source_ids_sha256": value_sha256([source["source_id"]])}
    fixture_corpus = make_corpus([source], admission_receipt=receipt, status="offline_fixture", allow_offline_fixture=True)
    verified = verify_corpus(fixture_corpus, allow_offline_fixture=True)
    started = time.monotonic()
    reuse_reports = []
    for _ in range(100):
        report = {}
        validate_corpus(verified, allow_offline_fixture=True, _verification_report=report)
        reuse_reports.append(report)
    reuse_seconds = time.monotonic() - started
    changes = {}
    for purpose, rows in current["cohorts"].items():
        old = {row["paper_id"] for row in previous["cohorts"][purpose]}
        new = {row["paper_id"] for row in rows}
        changes[purpose] = {"removed": sorted(old - new), "added": sorted(new - old),
                            "retained": len(old & new), "formal_admitted": 0,
                            "pending_family_audit": len(rows)}
    result = {
        "protocol": "human-source-hardening-audit-v1", "evidence_kind": "offline_source_bytes_and_metadata_only",
        "formal_corpus": False, "admitted": False,
        "test_substitute_contract_verification": "separate_unit_test_receipts",
        "real_40_acceptance": "not_run", "real_125_build": "not_run",
        "model_calls": {"embedding": 0, "generative": 0, "review": 0, "coco": 0},
        "source_bindings": {"samples": {"path": str(samples.resolve()), "sha256": file_sha256(samples)},
                            "previous_samples": {"path": str(previous_samples.resolve()), "sha256": file_sha256(previous_samples)},
                            "raw_train": {"path": str(raw_train.resolve()), "sha256": raw_digest.hexdigest()},
                            **code_bindings},
        "protected_inventory_record_counts": current["protected_inventory_record_counts"],
        "planning_pool": current["planning_pool"], "list_changes": changes,
        "selected_source_bytes": sorted(selected, key=lambda row: row["paper_id"]),
        "projection_scan_seconds": projection_scan_seconds, "actual_raw_verification_repetitions": measured_scans,
        "immutable_object_reuse": {"evidence_kind": "synthetic_fixture_microbenchmark", "repetitions": 100,
                                   "seconds": reuse_seconds, "raw_bytes_read": sum(r["raw_bytes_read"] for r in reuse_reports),
                                   "cache_key": "explicit fully verified immutable host object; never path or mtime"},
        "remaining_blockers": ["All 165 source papers still lack completed independent research-family evidence.",
                               "Known identity/title/path matches are exclusions, not proof that unknown family links do not exist.",
                               "Official OpenReview note IDs remain unverified; local content-derived IDs are explicit."],
    }
    if any(file_sha256(path) != code_bindings[key]["sha256"] for key, path in code_paths.items()):
        raise ValueError("Audit implementation changed during source verification")
    return atomic_write_json(Path(output_root) / "source-admission-and-performance.json", result, reject_symlink=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--previous-samples", type=Path, required=True)
    parser.add_argument("--raw-train", type=Path, default=Path("/data/xyj/shengao/OpenReview/train.jsonl"))
    parser.add_argument("--output-root", type=Path, required=True)
    print(audit(**vars(parser.parse_args())))


if __name__ == "__main__":
    main()
