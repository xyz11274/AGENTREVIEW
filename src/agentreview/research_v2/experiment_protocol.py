"""Frozen shared-memory experiment conditions and purpose-scoped data access.

Development validates sealed-test identity metadata. Test paper text, reference
reviews, and retrieval assets stay sealed until an explicit system-freeze receipt
authorizes final evaluation. Experimental sizes and budgets come from JSON.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ModelConfig
from .data import canonical_title
from .io import atomic_write_json, file_sha256, read_json, read_jsonl, value_sha256
from .models import Paper

EXPERIMENT_PROTOCOL = "shared-memory-experiment-v1"
SPLIT_PROTOCOL = "shared-memory-split-v1"
SPLIT_NAMES = ("build", "static", "rotating", "sealed_test")
PURPOSE_SPLITS = {
    "memory_build": "build",
    "selection": "static",
    "reflection": "rotating",
    "final_test": "sealed_test",
}


class ExperimentProtocolError(ValueError):
    """A shared experiment requires complete and consistent frozen conditions."""

    failure_category = "shared_data"


def _object(value: Any, name: str) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    raise ExperimentProtocolError(f"{name} requires an object")


def _text(value: Any, name: str) -> str:
    if isinstance(value, str) and value.strip() and value == value.strip():
        return value
    raise ExperimentProtocolError(f"{name} requires a nonempty trimmed string")


def _integer(value: Any, name: str, minimum: int = 1) -> int:
    if type(value) is int and value >= minimum:
        return value
    raise ExperimentProtocolError(f"{name} requires an integer >= {minimum}")


def _digest(value: Any, name: str) -> str:
    if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
        return value
    raise ExperimentProtocolError(f"{name} requires a SHA-256 digest")


def _choice(value: Any, allowed: set[str], name: str) -> str:
    if isinstance(value, str) and value in allowed:
        return value
    raise ExperimentProtocolError(f"{name} requires one of {sorted(allowed)}")


def normalized_content_sha256(text: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _reference(value: Any, root: Path, name: str, *, read: bool) -> dict[str, str]:
    ref = _object(value, name)
    raw = Path(_text(ref.get("path"), f"{name}.path")).expanduser()
    path = (root / raw).resolve() if raw.is_absolute() is False else raw.resolve()
    expected = _digest(ref.get("sha256"), f"{name}.sha256")
    if read and file_sha256(path) != expected:
        raise ExperimentProtocolError(f"{name} file identity differs from its frozen digest: {path}")
    return {"path": str(path), "sha256": expected}


def _identity(row: Any, name: str, *, require_content: bool = True) -> dict[str, Any]:
    value = dict(_object(row, name))
    for field in ("paper_id", "title", "work_family"):
        _text(value.get(field), f"{name}.{field}")
    for field in ("content_sha256", "normalized_content_sha256"):
        if require_content or field in value:
            _digest(value.get(field), f"{name}.{field}")
    versions = value.get("version_ids")
    if isinstance(versions, list) and len(versions) > 0:
        for version in versions:
            _text(version, f"{name}.version_ids")
        if len(set(versions)) == len(versions) and value["paper_id"] in versions:
            return value
    raise ExperimentProtocolError(f"{name}.version_ids requires unique study-version IDs including paper_id")


def _identity_keys(row: dict[str, Any]) -> set[tuple[str, str]]:
    keys = {
        ("id", row["paper_id"]),
        ("title", canonical_title(row["title"])),
        ("family", row["work_family"]),
        *(("id", version) for version in row["version_ids"]),
    }
    for field, kind in (("content_sha256", "content"), ("normalized_content_sha256", "normalized_content")):
        if field in row:
            keys.add((kind, row[field]))
    return keys


def _validate_paper_asset(row: dict[str, Any], split: str, name: str) -> Paper:
    asset = row["assets"]["paper"]
    _reference(asset, Path.cwd(), f"{name}.assets.paper", read=True)
    paper = Paper.from_dict(read_json(asset["path"]))
    actual = {
        "paper_id": paper.paper_id,
        "title": canonical_title(paper.title),
        "content_sha256": hashlib.sha256(paper.text.encode("utf-8")).hexdigest(),
        "normalized_content_sha256": normalized_content_sha256(paper.text),
    }
    expected = {key: row[key] for key in actual}
    expected["title"] = canonical_title(row["title"])
    if actual == expected:
        pass
    else:
        raise ExperimentProtocolError(f"{name} identity differs from its frozen paper asset")
    if paper.source.get("source_partition") == split:
        return paper
    raise ExperimentProtocolError(f"{name} paper source_partition requires {split}")


def _validate_s2_asset(ref: dict[str, str], split: str, splits: dict[str, list[dict[str, Any]]]) -> None:
    _reference(ref, Path.cwd(), f"frozen_s2.{split}", read=True)
    rows = read_jsonl(ref["path"])
    paper_ids = [row.get("paper_id") for row in rows]
    expected_ids = {row["paper_id"] for row in splits[split]}
    if len(paper_ids) == len(expected_ids) and set(paper_ids) == expected_ids:
        pass
    else:
        raise ExperimentProtocolError(f"frozen_s2.{split} requires exactly its split paper IDs")
    other_partition_keys = {
        key
        for name, identities in splits.items() if name != split
        for row in identities
        for key in _identity_keys(row)
    }
    for row in rows:
        if row.get("source_partition") == split and row.get("contains_human_review_data") is False:
            pass
        else:
            raise ExperimentProtocolError(f"frozen_s2.{split} requires source_partition={split} and contains_human_review_data=false")
        evidence_lists = [row[key] for key in ("retrieved_papers", "papers", "results") if key in row]
        if len(evidence_lists) > 0 and all(isinstance(items, list) for items in evidence_lists):
            pass
        else:
            raise ExperimentProtocolError(f"frozen_s2.{split} requires explicit retrieval result lists")
        for evidence in (value for items in evidence_lists for value in items):
            value = _object(evidence, f"frozen_s2.{split}.evidence")
            keys = set()
            for field in ("paperId", "paper_id", "id"):
                if isinstance(value.get(field), str) and value[field]:
                    keys.add(("id", value[field]))
            for field in ("externalIds", "external_ids"):
                external = value.get(field, {})
                if isinstance(external, dict):
                    for source, identifier in external.items():
                        if isinstance(identifier, str) and identifier:
                            keys.add(("id", identifier))
                            keys.add(("id", f"{str(source).casefold()}:{identifier}"))
            if isinstance(value.get("title"), str):
                keys.add(("title", canonical_title(value["title"])))
            for field, kind in (("work_family", "family"), ("content_sha256", "content"), ("normalized_content_sha256", "normalized_content")):
                if isinstance(value.get(field), str):
                    keys.add((kind, value[field]))
            if keys & other_partition_keys:
                raise ExperimentProtocolError(f"frozen_s2.{split} evidence overlaps another experiment partition")


def _validate_model(value: Any) -> dict[str, Any]:
    model = dict(_object(value, "model"))
    from dataclasses import fields
    if set(model) != {f.name for f in fields(ModelConfig)}:
        raise ExperimentProtocolError("Model parameters must all be explicitly frozen, without implicit defaults")
    try:
        return ModelConfig(**model).protocol_config()
    except (TypeError, ValueError) as exc:
        raise ExperimentProtocolError(f"Invalid API model configuration: {exc}") from exc


@dataclass(frozen=True)
class FrozenExperimentProtocol:
    path: Path
    document: dict[str, Any]
    protocol_sha256: str
    splits: dict[str, list[dict[str, Any]]]
    verified_corpus: Any = field(default=None, repr=False, compare=False)

    def records(self, split: str) -> list[dict[str, Any]]:
        _choice(split, set(SPLIT_NAMES), "split")
        # Callers receive copies so runtime preparation keeps the manifest frozen.
        import copy
        return copy.deepcopy(self.splits[split])

    def paper_paths(
        self,
        split: str,
        *,
        purpose: str,
        frozen_system_sha256: str | None = None,
    ) -> list[Path]:
        expected_split = PURPOSE_SPLITS.get(purpose)
        if expected_split == split:
            pass
        else:
            raise ExperimentProtocolError(f"Purpose {purpose!r} requires split {expected_split!r}")
        if split == "sealed_test":
            _digest(frozen_system_sha256, "final_test.frozen_system_sha256")
        if split == "build" and self.document.get("memory_source", {}).get("mode") == "human":
            # Human corpus admission deliberately does not require paper Markdown.
            return [Path(row["assets"]["paper"]["path"]) for row in self.records(split) if "paper" in row["assets"]]
        return [Path(row["assets"]["paper"]["path"]) for row in self.records(split)]

    def reference_assets(self, split: str, *, purpose: str, frozen_system_sha256: str | None = None) -> list[dict[str, str]]:
        self.paper_paths(split, purpose=purpose, frozen_system_sha256=frozen_system_sha256)
        if split in {"static", "rotating", "sealed_test"}:
            return [row["assets"]["coco_reference"] for row in self.records(split)]
        raise ExperimentProtocolError("CoCo reference access requires an evaluation split")

    def freeze(self, path: str | Path) -> Path:
        return atomic_write_json(path, {
            "protocol": "shared-memory-experiment-receipt-v1",
            "protocol_sha256": self.protocol_sha256,
            "config_path": str(self.path),
            "document": self.document,
            "split_identities": self.splits,
        })

    def validate_final_test_assets(self, *, frozen_system_sha256: str) -> None:
        """Open final assets after the caller verifies the frozen system receipt."""
        _digest(frozen_system_sha256, "final_test.frozen_system_sha256")
        rows = self.records("sealed_test")
        for index, row in enumerate(rows):
            name = f"splits.sealed_test.records[{index}]"
            for asset_name, asset in row["assets"].items():
                _reference(asset, Path.cwd(), f"{name}.assets.{asset_name}", read=True)
            _validate_paper_asset(row, "sealed_test", name)
        references = [row["assets"]["coco_reference"] for row in rows]
        reference = read_json(references[0]["path"])
        expected_ids = {row["paper_id"] for row in rows}
        if all(ref == references[0] for ref in references) and reference.get("partition") == "sealed_test" and set(reference.get("paper_ids", [])) == expected_ids:
            pass
        else:
            raise ExperimentProtocolError("Final test requires its exact partition-local CoCo reference manifest")
        conditions = self.document["non_memory_conditions"]
        if conditions["s2_mode"] == "frozen":
            _validate_s2_asset(conditions["frozen_s2"]["sealed_test"], "sealed_test", self.splits)


def load_experiment_protocol(path: str | Path) -> FrozenExperimentProtocol:
    source = Path(path).expanduser().resolve()
    document = dict(_object(read_json(source), "experiment"))
    if document.get("protocol") == EXPERIMENT_PROTOCOL and document.get("status") == "frozen":
        pass
    else:
        raise ExperimentProtocolError("experiment requires shared-memory-experiment-v1 and status=frozen")
    memory_source = document.get("memory_source")
    if not isinstance(memory_source, dict) or memory_source.get("mode") != "human":
        raise ExperimentProtocolError("Formal experiments require explicit human memory_source; old/missing modes removed")
    _text(document.get("experiment_id"), "experiment_id")
    document["model"] = _validate_model(document.get("model"))
    model = document["model"]
    outputs = _object(document.get("output_budgets"), "output_budgets")
    if set(outputs) != {"specialist", "meta", "reflection"}:
        raise ExperimentProtocolError("output_budgets requires explicit independent specialist/meta/reflection allowances")
    for stage, amount in outputs.items():
        _integer(amount, "output_budgets." + stage)
        if amount > model["max_output_tokens"]:
            raise ExperimentProtocolError("Stage output allowance exceeds model API output capacity")
    memory_source["corpus"] = _reference(memory_source.get("corpus"), source.parent, "memory_source.corpus", read=True)
    from .human_review_source import HumanSourceError, load_verified_corpus
    try:
        human_corpus = load_verified_corpus(memory_source["corpus"]["path"])
    except (HumanSourceError, OSError, KeyError, TypeError, ValueError) as exc:
        raise ExperimentProtocolError(f"Human experiment requires a formally admitted raw train corpus: {exc}") from exc
    memory_source["corpus_id"] = human_corpus["corpus_id"]
    human_mode = True
    generation = _object(document.get("generation"), "generation")
    expected_generation = {"paper_context_max_chars", "memory_build_llm_calls", "memory_read_llm_calls", "memory_query_mode"}
    if set(generation) != expected_generation:
        raise ExperimentProtocolError("generation contains unsupported/unknown/removed fields or omits explicit human parameters")
    if generation["paper_context_max_chars"] is not None:
        raise ExperimentProtocolError("Formal human experiments cannot truncate or compress paper context")
    if (type(generation["memory_build_llm_calls"]) is not int or generation["memory_build_llm_calls"] != 0
            or type(generation["memory_read_llm_calls"]) is not int or generation["memory_read_llm_calls"] != 0
            or generation["memory_query_mode"] != "deterministic"):
        raise ExperimentProtocolError("Human main experiment requires zero build/read LLM calls and deterministic fixed Query/reader")
    evolution = _object(document.get("evolution"), "evolution")
    for field, minimum in (("attempts", 0), ("rotating_sample_size", 1), ("random_seed", 0)):
        _integer(evolution.get(field), f"evolution.{field}", minimum)
    temperature = evolution.get("parent_temperature")
    if type(temperature) in {int, float} and math.isfinite(temperature) and temperature > 0:
        pass
    else:
        raise ExperimentProtocolError("evolution.parent_temperature requires a finite positive number")
    _choice(evolution.get("mutable_scope"), {"organize"}, "evolution.mutable_scope")
    if human_mode:
        _choice(evolution.get("organize_scope"), {"single_review"}, "evolution.organize_scope")
        reader_policy = _object(memory_source.get("reader_policy"), "memory_source.reader_policy")
        fixed_reader = {"protocol": "human-role-reader-v1", "summary_enabled": False,
                        "config": {"top_k": 20, "memory_tokens": 2048, "before_tokens": 128,
                                   "after_tokens": 128, "adjacent_tokens": 512}}
        if value_sha256(reader_policy) != value_sha256(fixed_reader):
            raise ExperimentProtocolError("Human main experiment requires the exact frozen human-role-reader-v1 policy without summary")
        comparison = _object(document.get("human_comparison"), "human_comparison")
        expected_comparison = {
            "protocol": "human-final-matched-comparison-v1", "final_groups": ["N", "F_matched", "E_matched"],
            "memory_cap": 2048, "max_options": 4096, "output_policy": "fixed",
            "output_tokens": outputs["specialist"],
            "freeze_all_pairs_before_generation": True, "summary_enabled": False,
        }
        if value_sha256(comparison) != value_sha256(expected_comparison):
            raise ExperimentProtocolError("human_comparison requires only N/F_matched/E_matched, memory_cap=2048, max_options=4096 and the same fixed model output allowance")
    _choice(evolution.get("reflection_scope"), {"scores_and_traces"}, "evolution.reflection_scope")
    failure = _object(document.get("failure_policy"), "failure_policy")
    for field in ("candidate_repairs", "round_repairs", "candidate_failures"):
        _integer(failure.get(field), f"failure_policy.{field}", 1 if field == "candidate_failures" else 0)
    _integer(failure.get("request_attempts"), "failure_policy.request_attempts")
    if "consecutive_candidate_failures" in failure:
        _integer(failure["consecutive_candidate_failures"], "failure_policy.consecutive_candidate_failures")
    if "random_streams_protocol" in evolution:
        _choice(evolution["random_streams_protocol"], {"sha256-separated-python-random-v1"}, "evolution.random_streams_protocol")
        _integer(evolution.get("detailed_reflection_cases"), "evolution.detailed_reflection_cases")
        if evolution["detailed_reflection_cases"] > evolution["rotating_sample_size"]:
            raise ExperimentProtocolError("Detailed cases cannot exceed rotating sample size")
    document["scoring_config"] = _reference(document.get("scoring_config"), source.parent, "scoring_config", read=True)
    embedding = _object(document.get("embedding"), "embedding")
    for field in ("provider", "model", "revision", "cache_path"):
        _text(embedding.get(field), f"embedding.{field}")
    if human_mode:
        compute = _object(embedding.get("human_compute_identity"), "embedding.human_compute_identity")
        if compute.get("offline_fixture") is True or compute.get("test_only") is True:
            raise ExperimentProtocolError("Formal human experiment cannot use offline fixture embedding identities")
        for field in ("model_id", "model_revision", "input_format", "pooling", "dtype", "lane", "attention", "input_contract"):
            _text(compute.get(field), f"embedding.human_compute_identity.{field}")
        for field in ("batch_size", "max_length"):
            _integer(compute.get(field), f"embedding.human_compute_identity.{field}")
        runtime = _object(compute.get("runtime"), "embedding.human_compute_identity.runtime")
        if not runtime:
            raise ExperimentProtocolError("Embedding human runtime must explicitly bind nonempty dependency versions")
        for package, version in runtime.items():
            _text(package, "embedding.human_compute_identity.runtime.package")
            _text(version, "embedding.human_compute_identity.runtime.version")
        _digest(compute.get("tokenizer_sha256"), "embedding.human_compute_identity.tokenizer_sha256")
        if (compute["model_id"] != embedding["model"] or compute["model_revision"] != embedding["revision"]
                or type(compute.get("normalize")) is not bool):
            raise ExperimentProtocolError("Human embedding compute identity must bind the selected original model/revision and explicit normalization")
    if isinstance(embedding.get("device"), str):
        pass
    else:
        raise ExperimentProtocolError("embedding.device requires an explicit string")
    if "remote_service" in embedding:
        service = _object(embedding["remote_service"], "embedding.remote_service")
        _text(service.get("url"), "embedding.remote_service.url")
        identity = _object(service.get("identity"), "embedding.remote_service.identity")
        if (identity.get("compute_dtype") != "float32" or identity.get("batch_size") != 1
                or identity.get("model_id") != embedding["model"]
                or identity.get("model_revision") != embedding["revision"]):
            raise ExperimentProtocolError("Remote embedding requires the pinned original FP32 model and batch=1")
        if type(service.get("max_tokens")) is not int or not 0 < service["max_tokens"] <= 1843:
            raise ExperimentProtocolError("Remote embedding token envelope must be within the validated 1843 tokens")
        for field in ("timeout_seconds", "health_timeout_seconds", "cpu_timeout_seconds"):
            if (type(service.get(field)) not in (int, float)
                    or not math.isfinite(service[field]) or service[field] <= 0):
                raise ExperimentProtocolError(f"Remote embedding requires finite positive {field}")
    if "remote_single_lane_service" in embedding:
        from urllib.parse import urlparse
        if "remote_service" in embedding:
            raise ExperimentProtocolError("Choose exactly one remote embedding service")
        service = _object(embedding["remote_single_lane_service"], "embedding.remote_single_lane_service")
        endpoint = urlparse(_text(service.get("url"), "embedding.remote_single_lane_service.url"))
        if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
                or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
            raise ExperimentProtocolError("Remote single-lane embedding requires a credential-free HTTP(S) URL")
        _digest(service.get("fingerprint"), "embedding.remote_single_lane_service.fingerprint")
        if service.get("human_compute_identity") != embedding["human_compute_identity"]:
            raise ExperimentProtocolError("Remote single-lane and human embedding identities must match")
        timeout = service.get("timeout_seconds")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ExperimentProtocolError("Remote single-lane embedding requires a finite positive timeout")
    non_memory = _object(document.get("non_memory_conditions"), "non_memory_conditions")
    _choice(non_memory.get("final_mode"), {"meta", "concat"}, "non_memory_conditions.final_mode")
    _choice(non_memory.get("s2_mode"), {"frozen", "off"}, "non_memory_conditions.s2_mode")
    non_memory["review_policy_program"] = _reference(non_memory.get("review_policy_program"), source.parent, "non_memory_conditions.review_policy_program", read=True)
    if "initial_memory_programs" in document:
        seeds = _object(document["initial_memory_programs"], "initial_memory_programs")
        expected_seeds = {"human-rule-field-paragraph-v1"}
        if set(seeds) != expected_seeds:
            raise ExperimentProtocolError("Initial programs require exactly " + ", ".join(sorted(expected_seeds)))
        document["initial_memory_programs"] = {
            name: _reference(ref, source.parent, f"initial_memory_programs.{name}", read=True)
            for name, ref in seeds.items()}
        if human_mode:
            from .human_organization import SEED_PATH
            if document["initial_memory_programs"]["human-rule-field-paragraph-v1"]["sha256"] != file_sha256(SEED_PATH):
                raise ExperimentProtocolError("Fixed human seed must retain human-rule-field-paragraph-v1 source identity")
    elif human_mode:
        raise ExperimentProtocolError("Human experiment requires its explicit frozen initial_memory_programs")
    dedup = _object(document.get("deduplication"), "deduplication")
    _choice(dedup.get("policy"), {"identity-family-normalized-content-v1"}, "deduplication.policy")
    dedup["family_audit"] = _reference(dedup.get("family_audit"), source.parent, "deduplication.family_audit", read=True)
    audit = _object(read_json(dedup["family_audit"]["path"]), "family_audit")
    if audit.get("status") == "complete":
        pass
    else:
        raise ExperimentProtocolError("family_audit requires status=complete")
    _text(audit.get("method"), "family_audit.method")
    split_refs = _object(document.get("splits"), "splits")
    if set(split_refs) == set(SPLIT_NAMES):
        pass
    else:
        raise ExperimentProtocolError(f"splits requires exactly {SPLIT_NAMES}")
    splits: dict[str, list[dict[str, Any]]] = {}
    seen: dict[tuple[str, str], tuple[str, str]] = {}
    design = document.get("evaluation_design", {})
    retain_history = design.get("historical_overlap_policy") == "retain-label-no-test-feedback"
    if retain_history:
        if (design.get("strictly_unseen_claim") is not False or design.get("test_feedback_to_search") is not False
                or design.get("all_arms_frozen_before_final") is not True):
            raise ExperimentProtocolError("Existing-benchmark diagnostics require explicit non-blind and no-test-feedback boundaries")
    for split in SPLIT_NAMES:
        ref = _reference(split_refs[split], source.parent, f"splits.{split}", read=True)
        split_refs[split] = ref
        manifest_path = Path(ref["path"])
        manifest = _object(read_json(manifest_path), f"splits.{split}.manifest")
        if manifest.get("protocol") == SPLIT_PROTOCOL and manifest.get("split") == split:
            pass
        else:
            raise ExperimentProtocolError(f"splits.{split} requires its named {SPLIT_PROTOCOL} manifest")
        rows = manifest.get("records")
        if isinstance(rows, list) and len(rows) > 0:
            pass
        else:
            raise ExperimentProtocolError(f"splits.{split}.records requires an explicit nonempty identity list")
        normalized = []
        split_paper_ids = set()
        for index, raw_row in enumerate(rows):
            name = f"splits.{split}.records[{index}]"
            human_build = human_mode and split == "build"
            row = _identity(raw_row, name, require_content=not human_build)
            if row["paper_id"] in split_paper_ids:
                raise ExperimentProtocolError("A split cannot duplicate the same paper ID")
            split_paper_ids.add(row["paper_id"])
            if row.get("source_partition") == split:
                pass
            else:
                raise ExperimentProtocolError(f"{name}.source_partition requires {split}")
            for key in _identity_keys(row):
                if key in seen:
                    previous = seen[key]
                    if not (retain_history and split == previous[0] == "sealed_test"):
                        raise ExperimentProtocolError(f"Data identity overlap ({key[0]}): {previous} and {(split, row['paper_id'])}")
                seen[key] = (split, row["paper_id"])
            assets = _object(row.get("assets", {}) if human_build else row.get("assets"), f"{name}.assets")
            required_assets = set() if human_build else ({"paper"} if split == "build" else {"paper", "coco_reference"})
            if required_assets <= set(assets):
                pass
            else:
                raise ExperimentProtocolError(f"{name}.assets requires {sorted(required_assets)}")
            row["assets"] = {
                asset_name: _reference(asset, manifest_path.parent, f"{name}.assets.{asset_name}", read=split != "sealed_test")
                for asset_name, asset in assets.items()
            }
            if human_build:
                if "paper" in row["assets"]:
                    for field in ("content_sha256", "normalized_content_sha256"):
                        _digest(row.get(field), f"{name}.{field}")
                    _validate_paper_asset(row, split, name)
                elif any(field in row for field in ("content_sha256", "normalized_content_sha256")):
                    raise ExperimentProtocolError("Human build body hashes require an actual optional paper asset; missing Markdown must not use fabricated hashes")
            elif split != "sealed_test":
                _validate_paper_asset(row, split, name)
            normalized.append(row)
        splits[split] = normalized
    if human_mode:
        from .human_review_source import evaluation_identity_sha256
        evaluation_hash = evaluation_identity_sha256(splits)
        if human_corpus["admission_receipt"]["evaluation_identity_sha256"] != evaluation_hash:
            raise ExperimentProtocolError("Human corpus family admission must bind the exact current evaluation identities")
        source_identities = {}
        for human_source in human_corpus["sources"]:
            identity = human_source["paper_identity"]
            existing = source_identities.setdefault(identity["paper_id"], identity)
            if existing != identity:
                raise ExperimentProtocolError("Human reviews disagree on their source paper/family identity")
        if set(source_identities) != {row["paper_id"] for row in splits["build"]}:
            raise ExperimentProtocolError("Human build manifest must contain exactly its admitted corpus paper IDs")
        for row in splits["build"]:
            identity = source_identities[row["paper_id"]]
            if (canonical_title(row["title"]) != canonical_title(identity["title"])
                    or row["work_family"] != identity["work_family"]
                    or set(row["version_ids"]) != set(identity["version_ids"])):
                raise ExperimentProtocolError("Human build metadata differs from admitted raw corpus/family receipt")
    audit_manifest_hashes = audit.get("split_manifest_sha256")
    if audit_manifest_hashes == {name: split_refs[name]["sha256"] for name in SPLIT_NAMES}:
        pass
    else:
        raise ExperimentProtocolError("family_audit requires the exact frozen split_manifest_sha256 mapping")
    history = document.get("historical_exposure_manifests")
    if isinstance(history, list) and len(history) > 0:
        pass
    else:
        raise ExperimentProtocolError("historical_exposure_manifests requires the previously exposed identity lists")
    sealed_keys = {key for row in splits["sealed_test"] for key in _identity_keys(row)}
    history_records = 0
    for index, value in enumerate(history):
        ref = _reference(value, source.parent, f"historical_exposure_manifests[{index}]", read=True)
        history[index] = ref
        manifest = _object(read_json(ref["path"]), f"historical_exposure_manifests[{index}]")
        rows = manifest.get("records")
        if isinstance(rows, list):
            pass
        else:
            raise ExperimentProtocolError("Historical exposure manifests require records")
        for row_index, raw_row in enumerate(rows):
            row = _identity(raw_row, f"history[{index}].records[{row_index}]")
            history_records += 1
            overlap = _identity_keys(row) & sealed_keys
            if overlap and not retain_history:
                raise ExperimentProtocolError(f"Sealed test overlaps historical exposure for {row['paper_id']}: {sorted(overlap)}")
    if retain_history:
        basis = _reference(design.get("original_evaluation_basis"), source.parent, "original_evaluation_basis", read=True)
        original = read_json(basis["path"])
        ids = original.get("paper_ids") or [row["paper_id"] for row in original["records"]]
        if ids != [row["paper_id"] for row in splits["sealed_test"]]:
            raise ExperimentProtocolError("Diagnostic final cohort must retain the entire original ordered evaluation manifest")
        _reference(design.get("historical_use_annotations"), source.parent, "historical_use_annotations", read=True)
    if history_records > 0:
        pass
    else:
        raise ExperimentProtocolError("Historical exposure validation requires a populated identity inventory")
    if evolution["rotating_sample_size"] <= len(splits["rotating"]):
        pass
    else:
        raise ExperimentProtocolError("evolution.rotating_sample_size exceeds the frozen rotating pool")
    s2 = _object(non_memory.get("frozen_s2"), "non_memory_conditions.frozen_s2")
    # Human build organizes raw Reviews and never reads source-paper S2.
    # Requiring a fabricated build retrieval file obscures that boundary.
    expected_s2 = {"static", "rotating", "sealed_test"} if non_memory["s2_mode"] == "frozen" else set()
    if set(s2) == expected_s2:
        for split in s2:
            s2[split] = _reference(s2[split], source.parent, f"frozen_s2.{split}", read=split != "sealed_test")
            if split != "sealed_test":
                _validate_s2_asset(s2[split], split, splits)
    else:
        raise ExperimentProtocolError("frozen_s2 requires exactly the three evaluation split assets in frozen mode, or an empty object for off mode; human build has no S2")
    document["token_accounting_admission"] = _reference(document.get("token_accounting_admission"), source.parent, "token_accounting_admission", read=True)
    from .human_token_admission import validate_token_admission
    try:
        validate_token_admission(document["token_accounting_admission"], model)
    except (ValueError, KeyError, OSError, TypeError) as exc:
        raise ExperimentProtocolError(f"Formal token accounting is unverified: {exc}") from exc
    return FrozenExperimentProtocol(source, document, value_sha256(document), splits, human_corpus)


def _pending_common_template() -> dict[str, Any]:
    """Produce a reviewable template; unresolved fields keep execution pending."""
    return {
        "protocol": EXPERIMENT_PROTOCOL,
        "status": "pending",
        "experiment_id": None,
        "model": {**ModelConfig().protocol_config(), "api_key_env": "ARK_API_KEY", "temperature": None, "enable_thinking": None},
        "generation": {name: None for name in (
            "paper_context_max_chars", "memory_build_llm_calls",
            "memory_read_llm_calls", "memory_query_mode",
        )},
        "evolution": {
            "attempts": None, "rotating_sample_size": None, "parent_temperature": None,
            "random_seed": None,
            "mutable_scope": "memory", "reflection_scope": "scores_and_traces",
        },
        "failure_policy": {"candidate_repairs": None, "round_repairs": None, "candidate_failures": None, "request_attempts": None},
        "scoring_config": {"path": None, "sha256": None},
        "embedding": {"provider": None, "model": None, "revision": None, "cache_path": None, "device": None},
        "non_memory_conditions": {
            "final_mode": None, "s2_mode": None,
            "review_policy_program": {"path": None, "sha256": None}, "frozen_s2": {},
        },
        "splits": {name: {"path": None, "sha256": None} for name in SPLIT_NAMES},
        "historical_exposure_manifests": [],
        "deduplication": {
            "policy": "identity-family-normalized-content-v1",
            "family_audit": {"path": None, "sha256": None},
        },
    }


def pending_human_experiment_template() -> dict[str, Any]:
    """Non-executable human organize-only plan; no test fixture admission escape."""
    value = _pending_common_template()
    value["memory_source"] = {
        "mode": "human", "corpus": {"path": None, "sha256": None}, "corpus_id": None,
        "vector_cache_root": None,
        "reader_policy": {"protocol": "human-role-reader-v1", "summary_enabled": False,
                          "config": {"top_k": 20, "memory_tokens": 2048, "before_tokens": 128,
                                     "after_tokens": 128, "adjacent_tokens": 512}},
    }
    value["generation"].update(memory_build_llm_calls=0, memory_read_llm_calls=0,
                               memory_query_mode="deterministic")
    value["evolution"].update(mutable_scope="organize", organize_scope="single_review")
    value["initial_memory_programs"] = {"human-rule-field-paragraph-v1": {"path": None, "sha256": None}}
    value["embedding"]["human_compute_identity"] = {
        "model_id": None, "model_revision": None, "tokenizer_sha256": None,
        "input_format": None, "pooling": None, "normalize": None,
        "dtype": None, "lane": None, "runtime": {},
        "attention": None, "batch_size": None, "max_length": None, "input_contract": None,
    }
    value["human_comparison"] = {
        "protocol": "human-final-matched-comparison-v1", "final_groups": ["N", "F_matched", "E_matched"],
        "memory_cap": 2048, "max_options": 4096, "output_policy": "fixed", "output_tokens": None,
        "freeze_all_pairs_before_generation": True, "summary_enabled": False,
    }
    value["output_budgets"] = {"specialist": None, "meta": None, "reflection": None}
    value["token_accounting_admission"] = {"path": None, "sha256": None}
    value["evidence_status"] = {
        "source_admission": "pending_family_audit", "embedding_runtime": "pending_verification",
        "offline_fixture_validation": "separate_test_receipt", "real_40_paper_acceptance": "pending", "real_review_and_coco": "not_started",
    }
    return value


def pending_experiment_template() -> dict[str, Any]:
    """The sole pending configuration is explicit human, never an implicit mode."""
    return pending_human_experiment_template()
