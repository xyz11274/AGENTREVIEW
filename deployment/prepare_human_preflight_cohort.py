"""Freeze the approved 5/10/20 cohort by identity hash, never by scores.

This derives new partition-local CoCo closures from unchanged historical source
rows. It does not read scores, generate reviews, invoke CoCo, or admit families.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))
from agentreview.research_v2.experiment_protocol import _identity_keys, _validate_paper_asset
from agentreview.research_v2.human_review_source import evaluation_identity_sha256
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


def ref(path):
    return {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}


def derive_jsonl(source, output, ids):
    if file_sha256(source["path"]) != source["sha256"]:
        raise ValueError("Historical reference source bytes changed")
    chosen = {}
    for raw in Path(source["path"]).read_bytes().splitlines(keepends=True):
        row = json.loads(raw)
        pid = str(row["id"])
        if pid in ids:
            if pid in chosen:
                raise ValueError("Historical reference repeats a paper")
            chosen[pid] = raw if raw.endswith(b"\n") else raw + b"\n"
    if set(chosen) != set(ids):
        raise ValueError("Reference source does not close selected identities")
    data = b"".join(chosen[pid] for pid in ids)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        if output.read_bytes() != data:
            raise ValueError("Derived immutable reference changed")
    else:
        output.write_bytes(data)
    return ref(output)


def prepare(output_root):
    root = Path(output_root).resolve()
    sources = {split: REPO / "data/paired" / split / "manifest.json"
               for split in ("static", "rotating", "sealed_test")}
    policy = {"protocol": "human-preflight-evaluation-sampling-v1",
              "seed": "human-preflight-evaluation-20261023-v1",
              "sizes": {"static": 5, "rotating": 10, "sealed_test": 20},
              "ranking": "SHA256(UTF8(seed + NUL + split + NUL + work_family + NUL + paper_id)); tie paper_id",
              "partition_order": ["static", "rotating", "sealed_test"],
              "conflict_rule": "skip an existing identity/version/title/family/content key; take next frozen hash",
              "source_bindings": {split: ref(path) for split, path in sources.items()},
              "score_access": False, "family_status": "independent family evidence still required"}
    policy_path = atomic_write_json(root / "sampling-policy.json", policy, reject_symlink=True)
    used, splits, receipts = set(), {}, {}
    for split in policy["partition_order"]:
        document = read_json(sources[split])
        def rank(row):
            text = "\0".join((policy["seed"], split, row["work_family"], row["paper_id"]))
            return hashlib.sha256(text.encode()).hexdigest(), row["paper_id"]
        selected = []
        for row in sorted(document["records"], key=rank):
            keys = _identity_keys(row)
            if keys & used:
                continue
            selected.append(row)
            used.update(keys)
            if len(selected) == policy["sizes"][split]:
                break
        if len(selected) != policy["sizes"][split]:
            raise ValueError("Requested cohort cannot be filled without known identity overlap")
        ids = [row["paper_id"] for row in selected]
        old_refs = selected[0]["assets"]["coco_reference"]
        if any(row["assets"]["coco_reference"] != old_refs for row in selected):
            raise ValueError("Partition has inconsistent historical reference sources")
        old = read_json(old_refs["path"])
        if file_sha256(old_refs["path"]) != old_refs["sha256"]:
            raise ValueError("Historical reference manifest changed")
        references = {"protocol": old["protocol"], "partition": split, "paper_ids": ids}
        if len(old["benchmark_files"]) != 1:
            raise ValueError("This exact-byte subset launcher requires one original benchmark file")
        references["benchmark_files"] = [derive_jsonl(old["benchmark_files"][0], root / split / "scoring-only/benchmark.jsonl", ids)]
        references["complete_human_classify_file"] = derive_jsonl(old["complete_human_classify_file"], root / split / "scoring-only/human.jsonl", ids)
        selection = read_json(old["reviewer_selection_file"]["path"])
        if file_sha256(old["reviewer_selection_file"]["path"]) != old["reviewer_selection_file"]["sha256"]:
            raise ValueError("Reviewer selection bytes changed")
        selection_path = atomic_write_json(root / split / "scoring-only/selection.json", {pid: selection[pid] for pid in ids}, reject_symlink=True)
        references["reviewer_selection_file"] = ref(selection_path)
        reference_path = atomic_write_json(root / split / "scoring-only/references.json", references, reject_symlink=True)
        rows = [{**row, "assets": {**row["assets"], "coco_reference": ref(reference_path)}} for row in selected]
        # Validates real frozen paper bytes/full content hashes without a model.
        for index, row in enumerate(rows):
            _validate_paper_asset(row, split, f"preflight.{split}.{index}")
        manifest = atomic_write_json(root / split / "manifest.json", {
            "protocol": "shared-memory-split-v1", "split": split, "records": rows,
            "preparation_status": "identity_assets_verified_family_evidence_pending",
            "sampling_policy": ref(policy_path)}, reject_symlink=True)
        splits[split] = rows
        receipts[split] = {"manifest": ref(manifest), "paper_ids": ids, "count": len(ids),
                           "paper_asset_checks": "passed", "family_admission": "pending",
                           "reference_record_bytes": "unchanged exact source JSONL rows"}
    receipt = {"protocol": "human-preflight-evaluation-cohort-preparation-v1",
               "status": "assets_prepared_family_evidence_pending", "formal_ready": False,
               "evaluation_identity_sha256": evaluation_identity_sha256(splits),
               "sampling_policy": ref(policy_path), "partitions": receipts,
               "evaluation_papers": 35, "human_build_papers": 125,
               "calls": {"generative": 0, "embedding": 0, "coco": 0},
               "family_boundary": "known identity keys checked; independent substantive-family audit required"}
    return atomic_write_json(root / "preparation-receipt.json", receipt, reject_symlink=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    print(prepare(parser.parse_args().output_root))
