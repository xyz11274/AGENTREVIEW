"""Derive partition-local frozen S2 views from existing external API records.

No retrieval is issued. Known cross-partition source identities are filtered by
the same frozen keys used by the formal loader; original API records remain.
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
from agentreview.research_v2.experiment_protocol import _identity_keys, _validate_s2_asset
from agentreview.research_v2.human_review_source import load_verified_corpus
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256
from agentreview.research_v2.s2 import S2_RECORD_BUILDER_SHA256, validate_frozen_s2_pool

S2_FIELDS = {"abstract", "authors", "externalIds", "openAccessPdf", "paperId", "publicationDate", "title", "url", "venue", "year"}


def ref(path):
    return {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}


def evidence_keys(row):
    result = set()
    for field in ("paperId", "paper_id", "id"):
        if isinstance(row.get(field), str) and row[field]:
            result.add(("id", row[field]))
    for field in ("externalIds", "external_ids"):
        if isinstance(row.get(field), dict):
            for source, identifier in row[field].items():
                if isinstance(identifier, str) and identifier:
                    result.update({("id", identifier), ("id", str(source).casefold() + ":" + identifier)})
    if isinstance(row.get("title"), str):
        result.add(("title", canonical_title(row["title"])))
    return result


def validate_metadata_only(evidence):
    """Check actual API metadata structure before declaring review-data absence."""
    if not isinstance(evidence, dict) or not set(evidence) <= S2_FIELDS:
        raise ValueError("S2 view refuses unknown fields instead of claiming absence of human reviews")
    for name in ("paperId", "title", "abstract", "url", "venue", "publicationDate"):
        if name in evidence and evidence[name] is not None and not isinstance(evidence[name], str):
            raise ValueError("S2 metadata string field has an invalid type")
    if not evidence.get("paperId") or not evidence.get("title"):
        raise ValueError("S2 metadata requires exact paperId and title")
    if "authors" in evidence:
        if not isinstance(evidence["authors"], list):
            raise ValueError("S2 authors must be structured metadata")
        for author in evidence["authors"]:
            if (not isinstance(author, dict) or not set(author) <= {"authorId", "name"}
                    or any(v is not None and not isinstance(v, str) for v in author.values())):
                raise ValueError("S2 author metadata contains unknown fields or invalid values")
    if "externalIds" in evidence:
        if (not isinstance(evidence["externalIds"], dict)
                or any(v is not None and type(v) not in (str, int) for v in evidence["externalIds"].values())):
            raise ValueError("S2 external IDs must be scalar metadata")
    if "openAccessPdf" in evidence and evidence["openAccessPdf"] is not None:
        pdf = evidence["openAccessPdf"]
        if (not isinstance(pdf, dict) or not set(pdf) <= {"url", "status", "license", "disclaimer"}
                or any(v is not None and not isinstance(v, str) for v in pdf.values())):
            raise ValueError("S2 PDF metadata contains unknown fields or invalid values")
    if "year" in evidence and evidence["year"] is not None and type(evidence["year"]) is not int:
        raise ValueError("S2 year requires integer metadata")


def prepare(*, cohort_root, build_corpus, output_root, acceptance_corpus=None):
    root = Path(output_root).resolve()
    if root.exists():
        raise ValueError("Use a new immutable S2 preparation directory")
    splits = {split: read_json(Path(cohort_root) / split / "manifest.json")["records"]
              for split in ("static", "rotating", "sealed_test")}
    corpus = load_verified_corpus(build_corpus)
    build = {source["paper_id"]: dict(source["paper_identity"]) for source in corpus["sources"]}
    splits["build"] = list(build.values())
    acceptance = load_verified_corpus(acceptance_corpus) if acceptance_corpus is not None else None
    acceptance_identities = ({source["paper_id"]: dict(source["paper_identity"]) for source in acceptance["sources"]}
                             if acceptance is not None else {})
    source_paths = {"development": REPO / "data/original/frozen_s2_external_development_v1.jsonl",
                    "final": REPO / "data/original/frozen_s2_coco1300_v1.jsonl"}
    query_paths = {"development": REPO / "data/original/s2_title_queries.jsonl",
                   "final": REPO / "data/original/coco_1300/s2_title_queries.jsonl"}
    original_validation = {}
    for key, path in source_paths.items():
        original_validation[key] = validate_frozen_s2_pool(
            pool_path=path, expected_count=275 if key == "development" else 1300,
            pool_version="frozen_s2_external_development_v1" if key == "development" else "frozen_s2_coco1300_v1",
            raw_limit=50, top_k=5, builder_sha256=S2_RECORD_BUILDER_SHA256, query_path=query_paths[key])
    policy = {"protocol": "human-preflight-frozen-s2-policy-v1", "s2_mode": "frozen",
              "source_bindings": {key: ref(path) for key, path in source_paths.items()},
              "source_query_bindings": {key: ref(path) for key, path in query_paths.items()},
              "build_corpus": ref(build_corpus), "build_corpus_id": corpus["corpus_id"],
              "cohort_manifests": {split: ref(Path(cohort_root) / split / "manifest.json")
                                   for split in ("static", "rotating", "sealed_test")},
              "field_allowlist": sorted(S2_FIELDS),
              "acceptance_corpus": ref(acceptance_corpus) if acceptance_corpus is not None else None,
              "cross_partition_rule": "Reject ID/external-ID/title matches to any actual evaluation paper or known version, including the target; also reject all human build/acceptance paper-family identity/title keys. Never replace missing query records with empty retrieval.",
              "metadata_declaration_basis": "Strict published-paper API field and nested-type whitelist; builder/target/query/record/result identities checked against original frozen bytes. No review/note/body/score field accepted. Not a new live API provenance assertion.",
              "deriver": ref(__file__),
              "live_retrieval_calls": 0}
    policy_path = atomic_write_json(root / "policy.json", policy, reject_symlink=True)
    originals, original_locators, queries = {}, {}, {}
    import hashlib
    for key, path in source_paths.items():
        originals[key], original_locators[key] = {}, {}
        for number, raw in enumerate(path.read_bytes().splitlines(keepends=True), 1):
            row = json.loads(raw)
            if row["paper_id"] in originals[key]: raise ValueError("Duplicate source S2 identity")
            originals[key][row["paper_id"]] = row
            original_locators[key][row["paper_id"]] = {"file": ref(path), "line": number,
                "line_sha256": hashlib.sha256(raw).hexdigest(), "record_sha256": row["record_sha256"],
                "whole_record_value_sha256": value_sha256(row)}
        queries[key] = {row["paper_id"]: row for row in map(json.loads, query_paths[key].read_text().splitlines())}
    receipts = {}
    forbidden = {key for identities in splits.values() for row in identities for key in _identity_keys(row)}
    forbidden.update(key for row in acceptance_identities.values() for key in _identity_keys(row))
    for split in ("static", "rotating", "sealed_test"):
        source_kind = "final" if split == "sealed_test" else "development"
        pool = originals[source_kind]
        rows, rejected, missing, retained_targets = [], [], [], []
        for identity in splits[split]:
            pid = identity["paper_id"]
            if pid not in pool:
                # Title equality is diagnostic only. Aliases require explicit
                # verified version evidence; never rename another query here.
                candidates = [r["paper_id"] for other_pool in originals.values() for r in other_pool.values()
                              if canonical_title(r["canonical_query_title"]) == canonical_title(identity["title"])]
                missing.append({"paper_id": pid, "title": identity["title"],
                                "canonical_title_candidates": candidates,
                                "reason": "no_exact_frozen_target_query_identity"})
                continue
            incoming = copy.deepcopy(pool[pid])
            target = queries[source_kind][pid]
            if canonical_title(target["canonical_query_title"]) != canonical_title(identity["title"]):
                raise ValueError("Exact S2 query ID has a different experiment title")
            retained = []
            for evidence in incoming["retrieved_papers"]:
                validate_metadata_only(evidence)
                conflicts = sorted(evidence_keys(evidence) & forbidden)
                if conflicts:
                    rejected.append({"paper_id": identity["paper_id"], "evidence_id": evidence.get("paperId"),
                                     "evidence_sha256": value_sha256(evidence), "conflicts": conflicts})
                else:
                    retained.append(evidence)
            incoming.pop("record_sha256")
            derived = {**incoming, "retrieved_papers": retained, "source_partition": split,
                         "contains_human_review_data": False, "preflight_policy": ref(policy_path),
                         "pool_version": "human-preflight-s2-" + split + "-v1",
                         "result_sha256": value_sha256(retained),
                         "derived_view_protocol": "human-frozen-s2-partition-view-v1",
                         "original_record_binding": original_locators[source_kind][pid]}
            derived["record_sha256"] = value_sha256(derived)
            rows.append(derived)
            retained_targets.append(target)
        if missing:
            receipts[split] = {"status": "pending_missing_frozen_target_records", "expected_count": len(splits[split]),
                               "available_exact_targets": len(rows), "missing": missing,
                               "formal_s2_asset_check": "not_run_incomplete_partition"}
            continue
        path = root / (split + ".jsonl")
        data = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
        if path.exists() and path.read_text() != data:
            raise ValueError("Immutable derived S2 view changed")
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(data)
        binding = ref(path)
        _validate_s2_asset(binding, split, splits)
        identity_check = validate_frozen_s2_pool(pool_path=path, expected_count=len(rows),
            pool_version="human-preflight-s2-" + split + "-v1", raw_limit=50, top_k=5,
            builder_sha256=S2_RECORD_BUILDER_SHA256, targets=retained_targets)
        receipts[split] = {"status": "passed", "view": binding, "paper_count": len(rows),
                           "retrieved_evidence_count": sum(len(row["retrieved_papers"]) for row in rows),
                           "cross_partition_exclusions": rejected, "formal_s2_asset_check": "passed",
                           "derived_record_result_target_identity_check": identity_check}
    all_ready = all(row["status"] == "passed" for row in receipts.values()) and acceptance is not None
    return atomic_write_json(root / "receipt.json", {"protocol": "human-preflight-frozen-s2-preparation-v1",
        "status": "frozen_assets_verified" if all_ready else "pending_missing_assets_or_acceptance_scope",
        "formal_s2_ready": all_ready, "policy": ref(policy_path), "partitions": receipts,
        "original_source_validation": original_validation,
        "live_retrieval_calls": 0, "model_calls": 0,
        "claim_boundary": "Original metadata values retained exactly, selected by frozen identity filters. Original raw-response files were not available, so their stored raw_response_sha256 is retained but not independently replayed. No new API results or no-hit records invented."}, reject_symlink=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort-root", type=Path, required=True)
    parser.add_argument("--build-corpus", type=Path, required=True)
    parser.add_argument("--acceptance-corpus", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    print(prepare(**vars(parser.parse_args())))
