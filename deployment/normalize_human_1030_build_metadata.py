#!/usr/bin/env python3
"""Derive one bounded build-title normalization without changing raw sources.

Only outer title whitespace in the 125-record build manifest can change.
Canonical identity, evaluation assets, corpus bytes and family determinations
stay fixed. A fresh manifest/audit/receipt records the original bindings.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.data import canonical_title
from agentreview.research_v2.experiment_protocol import _identity
from agentreview.research_v2.human_review_source import evaluation_identity_sha256, load_verified_corpus
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json


def binding(path):
    return {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}


def checked(ref):
    if binding(ref["path"])["sha256"] != ref["sha256"]:
        raise ValueError("Normalization input differs from its existing frozen binding")
    return read_json(ref["path"])


def normalize(source_receipt, output_root):
    source_receipt = Path(source_receipt).resolve()
    root = Path(output_root).absolute()
    if root.resolve() != root or not root.is_relative_to(REPO):
        raise ValueError("Use a canonical non-symlink output directory inside this checkout")
    if root.exists():
        raise ValueError("Metadata normalization requires a fresh output directory")
    original_receipt_ref = binding(source_receipt)
    receipt = read_json(source_receipt)
    if receipt.get("status") != "localized_inputs_verified" or receipt.get("formal_experiment_ready") is not False:
        raise ValueError("Normalize only the verified, not-yet-formally-ready local input receipt")
    original_build_ref = receipt["splits"]["build"]
    original_build = checked(original_build_ref)
    original_audit_ref = receipt["deduplication"]["family_audit"]
    original_audit = checked(original_audit_ref)
    corpus_document = checked(receipt["corpus"])
    if len(original_build["records"]) != 125:
        raise ValueError("This bounded derivation requires the existing 125-record build manifest")
    build = copy.deepcopy(original_build)
    changes = []
    for index, row in enumerate(build["records"]):
        title = row.get("title")
        if not isinstance(title, str):
            raise ValueError("Build titles must remain original string metadata")
        normalized = title.strip()
        if not normalized or canonical_title(normalized) != canonical_title(title):
            raise ValueError("Whitespace normalization must preserve canonical paper identity")
        if normalized != title:
            row["title"] = normalized
            changes.append({"record_index": index, "paper_id": row["paper_id"], "field": "title",
                            "original": title, "normalized": normalized})
        expected = {**original_build["records"][index], "title": normalized}
        if row != expected:
            raise ValueError("Only a build title's outer whitespace may change")
        _identity(row, f"normalized.build.records[{index}]", require_content=False)
    if len(changes) != 1:
        raise ValueError("Expected exactly the single observed build-title normalization")
    if {key: value for key, value in build.items() if key != "records"} != {
            key: value for key, value in original_build.items() if key != "records"}:
        raise ValueError("Build manifest fields other than record titles must be preserved")

    evaluation = {}
    for split in ("static", "rotating", "sealed_test"):
        document = checked(receipt["splits"][split])
        evaluation[split] = document["records"]
        for index, row in enumerate(document["records"]):
            _identity(row, f"preserved.{split}.records[{index}]")
    if evaluation_identity_sha256(evaluation) != receipt["evaluation_identity_sha256"]:
        raise ValueError("Evaluation identities changed during metadata normalization")
    verified = load_verified_corpus(receipt["corpus"]["path"])
    if verified["corpus_id"] != receipt["corpus"]["corpus_id"] or verified["corpus_id"] != corpus_document["corpus_id"]:
        raise ValueError("The admitted corpus identity must remain unchanged")
    identities = {source["paper_id"]: source["paper_identity"] for source in verified["sources"]}
    if set(identities) != {row["paper_id"] for row in build["records"]}:
        raise ValueError("The normalized build inventory differs from its admitted raw corpus")
    for row in build["records"]:
        identity = identities[row["paper_id"]]
        if (canonical_title(row["title"]) != canonical_title(identity["title"])
                or row["work_family"] != identity["work_family"]
                or row["version_ids"] != list(identity["version_ids"])):
            raise ValueError("Normalized build metadata differs from the original admitted family identity")

    build_path = atomic_write_json(root / "build.manifest.json", build, reject_symlink=True)
    normalization = {
        "protocol": "human-build-title-whitespace-normalization-v1",
        "source_receipt": original_receipt_ref, "source_build_manifest": original_build_ref,
        "source_family_audit": original_audit_ref, "changes": changes,
        "canonical_title_unchanged": True, "new_family_review": False,
        "evaluation_manifests_and_hashes_unchanged": True, "corpus_bytes_and_source_ids_unchanged": True,
        "claim_boundary": "Only outer whitespace in one build title was stripped. Raw human review text, raw source metadata, corpus bytes, evaluation partitions and the original family determinations are unchanged.",
        "script": binding(__file__),
    }
    audit = copy.deepcopy(original_audit)
    audit["split_manifest_sha256"]["build"] = binding(build_path)["sha256"]
    audit["metadata_normalization"] = normalization
    audit_path = atomic_write_json(root / "family-audit.json", audit, reject_symlink=True)
    derived = copy.deepcopy(receipt)
    derived["splits"]["build"] = binding(build_path)
    derived["deduplication"]["family_audit"] = binding(audit_path)
    derived["metadata_normalization"] = {**normalization, "production_corpus_validation": "passed",
        "identity_records_validated": sum(len(rows) for rows in evaluation.values()) + len(build["records"])}
    if audit["split_manifest_sha256"] != {name: ref["sha256"] for name, ref in derived["splits"].items()}:
        raise ValueError("Derived family audit must bind the exact current split manifest hashes")
    if binding(source_receipt) != original_receipt_ref:
        raise ValueError("Source receipt changed while normalization was running")
    checked(original_build_ref)
    checked(original_audit_ref)
    checked(receipt["corpus"])
    target = atomic_write_json(root / "receipt.json", derived, reject_symlink=True)
    return {"receipt": binding(target), "status": derived["status"], "changes": changes,
            "counts": derived["counts"], "corpus_id": verified["corpus_id"],
            "evaluation_identity_sha256": derived["evaluation_identity_sha256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-receipt", type=Path, default=REPO / "data/human-smallflow-1030-20261029/receipt.json")
    parser.add_argument("--output-root", type=Path, default=REPO / "data/human-smallflow-1030-20261029/metadata-normalization-v1")
    print(json.dumps(normalize(**vars(parser.parse_args())), ensure_ascii=False))


if __name__ == "__main__":
    main()
