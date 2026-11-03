#!/usr/bin/env python3
"""Localize the admitted 125/5/10/20 human experiment without new judgments.

Source review text, paper identities and historical family determinations stay
fixed. Derived JSON bindings and content identities are recomputed bottom-up.
The raw OpenReview export is the explicitly shared host trust root. Evaluation
paper bodies and scoring JSONL are hashed as opaque bytes, never interpreted.
No generation, embedding, network transport or score loading occurs here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.experiment_protocol import _identity_keys
from agentreview.research_v2.human_review_source import (
    evaluation_identity_sha256, load_verified_corpus, make_corpus,
)
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


def binding(path):
    return {"path": str(Path(path).resolve()), "sha256": file_sha256(path)}


class LocalClosure:
    """Rebind the existing JSON dependency DAG, checking every original digest."""

    def __init__(self, root, legacy_root, explicit_targets):
        self.root = root
        self.legacy_root = legacy_root
        self.explicit_targets = explicit_targets
        self.memo = {}
        self.active = set()
        self.digests = {}
        self.digest_cache = {}
        self.inventory = []
        self.external = {}
        self.historical = {}

    def local_path(self, path):
        path = Path(path).expanduser()
        if not path.is_absolute():
            path = REPO / path
        if path.is_relative_to(self.legacy_root):
            return REPO / path.relative_to(self.legacy_root)
        return path

    def digest(self, path):
        path = Path(path)
        if path not in self.digest_cache:
            self.digest_cache[path] = file_sha256(path)
        return self.digest_cache[path]

    def check(self, ref):
        source = self.local_path(ref["path"])
        if self.digest(source) != ref["sha256"]:
            # Some provenance records deliberately bind an earlier version of
            # a script. Restore that exact blob as data, never relabel the
            # current executable with an old digest or execute the old script.
            key = (source, ref["sha256"])
            if key not in self.historical:
                relative = source.relative_to(REPO).as_posix()
                commits = subprocess.check_output(
                    ["git", "log", "--all", "--format=%H", "--", relative], cwd=REPO, text=True,
                ).splitlines()
                for commit in commits:
                    result = subprocess.run(["git", "show", commit + ":" + relative], cwd=REPO,
                                            capture_output=True, check=False)
                    if result.returncode == 0 and hashlib.sha256(result.stdout).hexdigest() == ref["sha256"]:
                        archived = self.root / "historical-bytes" / ref["sha256"] / relative
                        archived.parent.mkdir(parents=True, exist_ok=True)
                        with archived.open("xb") as stream:
                            stream.write(result.stdout)
                        self.historical[key] = archived
                        break
                else:
                    raise ValueError(f"Neither copied bytes nor a historical Git blob matches: {source}")
            return self.historical[key]
        return source

    def key(self, ref):
        return self.local_path(ref["path"]), ref["sha256"]

    def dependencies(self, value, trail=()):
        if isinstance(value, dict):
            if isinstance(value.get("path"), str) and isinstance(value.get("sha256"), str):
                yield value, trail
            for key, child in value.items():
                yield from self.dependencies(child, trail + (key,))
        elif isinstance(value, list):
            for child in value:
                yield from self.dependencies(child, trail)

    def transform(self, value):
        if isinstance(value, dict):
            result = {key: self.transform(child) for key, child in value.items()}
            if isinstance(value.get("path"), str) and isinstance(value.get("sha256"), str):
                key = self.key(value)
                if key in self.memo:
                    result.update(self.memo[key])
            if result != value:
                self.digests[value_sha256(value)] = value_sha256(result)
            return result
        if isinstance(value, list):
            result = [self.transform(child) for child in value]
            if result != value:
                self.digests[value_sha256(value)] = value_sha256(result)
            return result
        if isinstance(value, str):
            if value.startswith(str(self.legacy_root) + "/"):
                return str(self.local_path(value))
            return self.digests.get(value, value)
        return value

    def register(self, source, target, *, kind, original_ref=None):
        original = self.digest(source)
        migrated = binding(target)
        self.memo[self.key(original_ref) if original_ref else (source, original)] = migrated
        self.digests[original] = migrated["sha256"]
        self.inventory.append({"original_local_bytes": {"path": str(source), "sha256": original},
                               "localized": migrated, "kind": kind})
        return migrated

    def migrate(self, ref, *, opaque=False):
        source = self.check(ref)
        if not source.is_relative_to(REPO):
            self.external[str(source)] = {"path": str(source), "sha256": ref["sha256"]}
            return {"path": str(source), "sha256": ref["sha256"]}
        key = self.key(ref)
        if key in self.memo:
            return self.memo[key]
        if key in self.active:
            raise ValueError(f"Historical input dependency cycle: {source}")
        self.active.add(key)
        try:
            if opaque or source.suffix != ".json":
                return self.register(source, source, kind="identical_local_opaque_bytes", original_ref=ref)
            document = read_json(source)
            # Resolve every reference first so standalone object/file digests
            # inside the parent can follow their already materialized targets.
            for child, trail in self.dependencies(document):
                self.migrate(child, opaque=trail[-2:] == ("assets", "paper"))
            localized = self.transform(document)
            target = self.explicit_targets.get(source)
            if localized == document and target is None:
                return self.register(source, source, kind="identical_local_json_bytes", original_ref=ref)
            target = target or self.root / "dependencies" / source.relative_to(REPO)
            atomic_write_json(target, localized, reject_symlink=True)
            return self.register(source, target, kind="derived_json_rebound_bottom_up", original_ref=ref)
        finally:
            self.active.remove(key)


def prepare(output_root, source_config):
    root = Path(output_root).absolute()
    if not root.is_relative_to(REPO) or root.resolve() != root:
        raise ValueError("Use a canonical, non-symlink output directory inside this checkout")
    if root.exists():
        raise ValueError("Localizing inputs requires a fresh output directory")
    source_config = Path(source_config).resolve()
    config = read_json(source_config)
    legacy_root = REPO.parent / "AgentReview_0930"
    manifest_sources = {
        split: REPO / Path(ref["path"]).relative_to(legacy_root)
        for split, ref in config["splits"].items()
    }
    closure = LocalClosure(root, legacy_root, {
        source: root / split / "manifest.json" for split, source in manifest_sources.items()
    })
    original_corpus_ref = config["memory_source"]["corpus"]
    corpus_source = closure.check(original_corpus_ref)
    original = load_verified_corpus(corpus_source).as_dict()
    original_ids = [source["source_id"] for source in original["sources"]]
    root.mkdir(parents=True)

    manifests = {}
    for split in ("static", "rotating", "sealed_test"):
        manifests[split] = closure.migrate(config["splits"][split])
    evaluation = {split: read_json(ref["path"])["records"] for split, ref in manifests.items()}
    evaluation_hash = evaluation_identity_sha256(evaluation)
    if evaluation_hash != original["admission_receipt"]["evaluation_identity_sha256"]:
        raise ValueError("Path localization changed the admitted evaluation identity inventory")

    # The production constructor and verifier recompute identities and check
    # every original message against the complete trusted raw export.
    for ref, trail in closure.dependencies(original):
        closure.migrate(ref, opaque=trail[-2:] == ("assets", "paper"))
    localized_sources = []
    for source in original["sources"]:
        localized = closure.transform(source)
        localized["source_sha256"] = value_sha256({
            key: value for key, value in localized.items() if key != "source_sha256"
        })
        if (localized["source_id"] != source["source_id"] or
                localized["fields"] != source["fields"] or
                localized["original_message"] != source["original_message"] or
                localized["family_receipt"]["family_id"] != source["family_receipt"]["family_id"]):
            raise ValueError("Localization changed raw review content or the original family determination")
        localized_sources.append(localized)
    corpus = make_corpus(localized_sources, admission_receipt=closure.transform(original["admission_receipt"]))
    corpus_path = atomic_write_json(root / "corpus.json", corpus, reject_symlink=True)
    corpus_ref = closure.register(corpus_source, corpus_path, kind="production_make_corpus_rebuilt_identity")
    manifests["build"] = closure.migrate(config["splits"]["build"])
    rows = {split: read_json(ref["path"])["records"] for split, ref in manifests.items()}
    if {split: len(value) for split, value in rows.items()} != {"build": 125, "static": 5, "rotating": 10, "sealed_test": 20}:
        raise ValueError("This migration must preserve the exact original 125/5/10/20 cohort")
    seen = set()
    for split in ("build", "static", "rotating", "sealed_test"):
        for row in rows[split]:
            keys = _identity_keys(row)
            if keys & seen:
                raise ValueError("Localized partitions share an identity/family/content key")
            seen.update(keys)
    if {source["paper_id"] for source in corpus["sources"]} != {row["paper_id"] for row in rows["build"]}:
        raise ValueError("Localized build manifest differs from the admitted corpus")
    if [source["source_id"] for source in corpus["sources"]] != original_ids:
        raise ValueError("The exact original ordered raw review sources must be preserved")

    history = [closure.migrate(ref) for ref in config["historical_exposure_manifests"]]
    annotations = closure.migrate(config["evaluation_design"]["historical_use_annotations"])
    old_audit_path = closure.check(config["deduplication"]["family_audit"])
    old_audit = read_json(old_audit_path)
    evaluation_review = closure.migrate(old_audit["evaluation_family_review"])
    verified = load_verified_corpus(corpus_path)
    admission_path = atomic_write_json(root / "source-admission.json", {
        "protocol": "human-source-admission-path-localization-v1", "status": "source_admission_passed",
        "admitted": True, "test_only": False, "corpus": corpus_ref,
        "corpus_id": corpus["corpus_id"], "evaluation_identity_sha256": evaluation_hash,
        "papers": 125, "reviews": len(corpus["sources"]),
        "source_characters": sum(len(text) for source in corpus["sources"] for text in source["fields"].values()),
        "original_corpus_sha256": original_corpus_ref["sha256"], "original_corpus_id": original["corpus_id"],
        "original_family_audit_sha256": config["deduplication"]["family_audit"]["sha256"],
        "original_evaluation_identity_preserved": True, "source_ids_and_original_messages_preserved": True,
        "verification_report": dict(verified.validation_report),
        "claim_boundary": "Path and digest migration only; original dated Codex family determinations retained. No new substantive family review, official note verification, model acceptance or effectiveness claim.",
        "calls": {"generative": 0, "embedding": 0, "coco": 0},
    }, reject_symlink=True)
    family_path = atomic_write_json(root / "family-audit.json", {
        "status": "complete", "method": old_audit["method"] + "; preserved determination, local paths rebound without new family judgments",
        "limitations": old_audit["limitations"], "source_admission": binding(admission_path),
        "evaluation_family_review": evaluation_review,
        "split_manifest_sha256": {split: manifests[split]["sha256"] for split in manifests},
        "original_family_audit_sha256": config["deduplication"]["family_audit"]["sha256"],
    }, reject_symlink=True)
    # Verify every new bound file, including references in derived evidence.
    bound_count = 0
    for artifact in root.rglob("*.json"):
        if artifact.name == "receipt.json":
            continue
        for ref, _ in closure.dependencies(read_json(artifact)):
            if Path(ref["path"]).is_relative_to(legacy_root):
                raise ValueError("A localized artifact still actively references the sibling checkout")
            if closure.digest(ref["path"]) != ref["sha256"]:
                raise ValueError(f"Localized reference digest mismatch: {ref['path']}")
            bound_count += 1
    inventory_path = atomic_write_json(root / "migration-inventory.json", {
        "protocol": "human-input-localization-inventory-v1", "files": closure.inventory,
        "explicit_shared_external_inputs": list(closure.external.values()),
    }, reject_symlink=True)
    receipt = {
        "protocol": "human-smallflow-1030-inputs-v1", "status": "localized_inputs_verified",
        "formal_experiment_ready": False, "source_configuration": binding(source_config),
        "corpus": {**corpus_ref, "corpus_id": corpus["corpus_id"]},
        "splits": manifests, "historical_exposure_manifests": history,
        "deduplication": {"policy": config["deduplication"]["policy"], "family_audit": binding(family_path)},
        "evaluation_design": {**config["evaluation_design"], "original_evaluation_basis": manifests["sealed_test"],
                              "historical_use_annotations": annotations},
        "evaluation_identity_sha256": evaluation_hash,
        "counts": {"build": 125, "reviews": len(corpus["sources"]), "static": 5, "rotating": 10, "sealed_test": 20},
        "migration_inventory": binding(inventory_path), "verified_bound_references": bound_count,
        "claim_boundary": "The cohort and prior family decisions are unchanged. Current local paths and cryptographic bindings were recomputed. Runtime/model/token/CoCo acceptance is separate.",
        "calls": {"generative": 0, "embedding": 0, "coco": 0}, "script": binding(__file__),
    }
    atomic_write_json(root / "receipt.json", receipt, reject_symlink=True)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=REPO / "data/human-smallflow-1030-20261029")
    parser.add_argument("--source-config", type=Path, default=REPO / "AgentReview/configs/human_memory_experiment.preflight-20261023.pending.json")
    receipt = prepare(**vars(parser.parse_args()))
    print(json.dumps({"status": receipt["status"], "counts": receipt["counts"],
                      "evaluation_identity_sha256": receipt["evaluation_identity_sha256"],
                      "receipt": str(Path(receipt["splits"]["build"]["path"]).parents[1] / "receipt.json")}))


if __name__ == "__main__":
    main()
