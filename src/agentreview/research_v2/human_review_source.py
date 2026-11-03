"""Frozen raw-train human reviews, with explicit admission and fixture identities.

This module imports no model client.  A located human message is deliberately
not a SpecialistReview: its identity describes the raw record, never AI output.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from .io import file_sha256, read_json, value_sha256
from .data import canonical_title

SOURCE_PROTOCOL = "human-review-source-v1"
CORPUS_PROTOCOL = "human-review-corpus-v1"
DATASET = "OpenReview/train.jsonl"
# A receipt is not allowed to name its own trust root. The host configures it
# through the environment; tests may override this hook explicitly.
TRUSTED_RAW_TRAIN_PATH = None
FIELD_KEYS = (
    "review", "main_review", "strengths", "weaknesses", "questions",
    "limitations", "strength_and_weaknesses", "strengths_and_weaknesses",
    "clarity,_quality,_novelty_and_reproducibility", "needs_ethics_review",
)
FIELD_POLICY = {"protocol": "human-review-field-policy-v1", "fields": ["value." + key for key in FIELD_KEYS]}
FIELD_POLICY["sha256"] = value_sha256(FIELD_POLICY)


class HumanSourceError(ValueError):
    """An unadmitted or unverifiable human source cannot become memory."""


_VERIFIED_SEAL = object()


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


class VerifiedCorpus(Mapping):
    """Process-local immutable copy of completely verified source bytes.

    Reuse this object, not a path/mtime cache. Raw files changing afterwards do
    not mutate these frozen original strings. A fresh load validates files anew.
    It is neither JSON-persisted nor restored from untrusted serialization.
    """
    __slots__ = ("_canonical", "_data", "_seal", "_report")

    def __init__(self, corpus, *, _seal=None, report=None):
        if _seal is not _VERIFIED_SEAL:
            raise HumanSourceError("VerifiedCorpus must be created by host verification")
        canonical = json.dumps(corpus, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        object.__setattr__(self, "_canonical", canonical)
        object.__setattr__(self, "_data", _freeze(json.loads(canonical)))
        object.__setattr__(self, "_report", _freeze(report or {}))
        object.__setattr__(self, "_seal", _VERIFIED_SEAL)

    def __setattr__(self, name, value):
        raise TypeError("VerifiedCorpus is immutable")

    def __getitem__(self, key):
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def __reduce__(self):
        raise TypeError("VerifiedCorpus cannot be deserialized; reverify source files")

    def as_dict(self):
        if self._seal is not _VERIFIED_SEAL:
            raise HumanSourceError("Invalid verified corpus seal")
        return json.loads(self._canonical)

    @property
    def validation_report(self):
        return self._report


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _digest(value, name):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise HumanSourceError(f"{name} requires a SHA-256 digest")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise HumanSourceError(f"{name} requires nonempty text")
    return value


def _integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise HumanSourceError(f"{name} requires an integer >= {minimum}")
    return value


def extract_fields(message, field_policy=None):
    """Extract exact string fields; standalone summaries and unknown keys stay raw."""
    policy = FIELD_POLICY if field_policy is None else field_policy
    allowed = policy.get("fields") if isinstance(policy, dict) else None
    if (not isinstance(allowed, list) or not allowed or any(not isinstance(field, str) for field in allowed)
            or len(allowed) != len(set(allowed))
            or any(field not in FIELD_POLICY["fields"] for field in allowed)):
        raise HumanSourceError("Field policy must be an explicit subset of the verified value fields")
    if (not isinstance(message, list) or len(message) != 2 or message[0] != "Reviewer"
            or not isinstance(message[1], dict) or "scores" not in message[1]):
        raise HumanSourceError("Human source requires a scored Reviewer message")
    body = message[1].get("value")
    if not isinstance(body, dict):
        raise HumanSourceError("Human source requires raw payload.value fields")
    result = {}
    for key, raw in body.items():
        field = "value." + key
        if field not in allowed:
            continue
        if isinstance(raw, str):
            text = raw
        elif isinstance(raw, dict) and set(raw) == {"value"} and isinstance(raw["value"], str):
            field, text = field + ".value", raw["value"]
        else:
            raise HumanSourceError(f"Raw field {field} must be text, never clean sentence indices")
        if text.strip():
            result[field] = text
    if not result:
        raise HumanSourceError("Human source has no nonempty admitted value body")
    return result


def source_id_for(source):
    provenance = source["provenance"]
    return "hr-" + value_sha256({
        "source_dataset": source["source_dataset"], "paper_id": source["paper_id"],
        "file_sha256": provenance["sha256"],
        "line": provenance["line"], "thread": provenance["thread"], "message": provenance["message"],
        "original_message": source["original_message"],
    })


def evaluation_identity_sha256(splits):
    """Bind family admission to the exact three evaluation identity inventories."""
    keys = ("paper_id", "title", "work_family", "version_ids", "content_sha256", "normalized_content_sha256")
    return value_sha256({split: [{key: row[key] for key in keys if key in row}
                                for row in splits[split]]
                         for split in ("static", "rotating", "sealed_test")})


def _asset_metadata(record):
    result = {}
    for asset, key in (("markdown", "MD_path"), ("pdf", "PDF_path")):
        raw_path = record.get(key)
        if raw_path is not None and not isinstance(raw_path, str):
            raise HumanSourceError(f"Raw {key} metadata must be a string or null")
        absent = raw_path is None or not raw_path.strip()
        result[asset] = {"raw_path": raw_path, "status": "missing" if absent else "unresolved",
                         "basis": "raw_path_absent" if absent else "raw_path_not_verified"}
    # This is an original export label, not a host claim that a readable and
    # complete Markdown/PDF or the correct paper version has been verified.
    result["raw_pdf_version_correct"] = record.get("PDF_version_correct")
    return result


def _bound_document(binding, *, cache=None):
    if not isinstance(binding, dict) or set(binding) != {"path", "sha256"}:
        raise HumanSourceError("Family evidence requires exact path and SHA-256 bindings")
    try:
        path = Path(_text(binding.get("path"), "evidence.path")).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise HumanSourceError("Family evidence path is unreadable or invalid") from exc
    expected = _digest(binding.get("sha256"), "evidence.sha256")
    key = (str(path), expected)
    if cache is not None and key in cache:
        return cache[key]
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise HumanSourceError("Family evidence bytes cannot be read") from exc
    if hashlib.sha256(raw).hexdigest() != expected:
        raise HumanSourceError("Family evidence bytes changed")
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HumanSourceError("Family evidence must be structured JSON") from exc
    if cache is not None:
        cache[key] = value
    return value


def _evidence_inventory(evidence, *, cache=None):
    refs = evidence.get("protected_evaluation")
    if not isinstance(refs, dict) or set(refs) != {"static", "rotating", "sealed_test"}:
        raise HumanSourceError("Structured family evidence requires all three actual evaluation manifests")
    splits = {}
    for split, binding in refs.items():
        document = _bound_document(binding, cache=cache)
        rows = document.get("records") if isinstance(document, dict) else None
        if not isinstance(rows, list) or not rows:
            raise HumanSourceError("Family evidence requires nonempty evaluation identity records")
        for row in rows:
            if not isinstance(row, dict):
                raise HumanSourceError("Malformed protected evaluation identity")
            for name in ("paper_id", "title", "work_family"):
                _text(row.get(name), "evaluation." + name)
            versions = row.get("version_ids")
            if (not isinstance(versions, list) or row["paper_id"] not in versions
                    or any(not isinstance(version, str) or not version for version in versions)
                    or len(versions) != len(set(versions))):
                raise HumanSourceError("Evaluation identity requires explicit version membership")
        splits[split] = rows
    if evaluation_identity_sha256(splits) != evidence.get("evaluation_identity_sha256"):
        raise HumanSourceError("Structured family evidence differs from actual evaluation inventory")
    return splits


def _receipt(receipt, *, paper_id=None, allow_offline_fixture=False, cache=None):
    if not isinstance(receipt, dict):
        raise HumanSourceError("A family/admission receipt is required")
    expected = "human-family-admission-v1" if paper_id is not None else "human-corpus-admission-v1"
    if receipt.get("protocol") != expected:
        raise HumanSourceError(f"Admission receipt requires {expected}")
    fixture = receipt.get("status") == "offline_fixture"
    if fixture:
        if not allow_offline_fixture or receipt.get("test_only") is not True:
            raise HumanSourceError("offline_fixture receipt is test-only and requires explicit opt-in")
    elif receipt.get("status") != "passed" or receipt.get("test_only") is not False:
        raise HumanSourceError("Formal corpus requires a passed non-test admission receipt")
    if receipt.get("unresolved") != [] or receipt.get("conflicts") != []:
        raise HumanSourceError("Unresolved or conflicting family identity must remain quarantined")
    _digest(receipt.get("evaluation_identity_sha256"), "receipt.evaluation_identity_sha256")
    if paper_id is not None:
        if receipt.get("paper_id") != paper_id:
            raise HumanSourceError("Family receipt must bind its exact paper_id")
        _text(receipt.get("family_id"), "receipt.family_id")
    if not fixture:
        evidence = receipt.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise HumanSourceError("Formal admission requires independently bound family evidence")
        for binding in evidence:
            document = _bound_document(binding, cache=cache)
            if (not isinstance(document, dict)
                    or document.get("protocol") != "human-family-evidence-v2"
                    or document.get("status") != "complete" or document.get("test_only") is not False
                    or document.get("unresolved") != [] or document.get("conflicts") != []):
                raise HumanSourceError("Formal admission requires structured family evidence v2, not a status assertion")
            if document.get("evaluation_identity_sha256") != receipt["evaluation_identity_sha256"]:
                raise HumanSourceError("Family evidence does not bind the receipt evaluation identity")
            _evidence_inventory(document, cache=cache)
    return fixture


def _verify_family_evidence(source, *, cache=None):
    receipt = source["family_receipt"]
    for binding in receipt["evidence"]:
        evidence = _bound_document(binding, cache=cache)
        identity = evidence.get("source_identity")
        expected = {
            **source["paper_identity"], "raw_path": str(Path(source["provenance"]["path"]).resolve()),
            "raw_sha256": source["provenance"]["sha256"],
            "raw_line": source["provenance"]["line"],
            "record_sha256": source["provenance"]["record_sha256"],
            "asset_status": source["asset_status"],
        }
        if identity != expected:
            raise HumanSourceError("Structured family evidence differs from exact raw source identity")
        audit = evidence.get("family_resolution")
        if (not isinstance(audit, dict) or audit.get("status") != "verified"
                or audit.get("method") not in {"documented_manual_review", "verified_version_graph"}
                or not isinstance(audit.get("reviewer"), str) or not audit["reviewer"].strip()
                or not isinstance(audit.get("evidence"), list) or not audit["evidence"]):
            raise HumanSourceError("Family resolution requires review provenance and bound supporting evidence")
        for reference in audit["evidence"]:
            # Read and hash supporting bytes. They document a human/graph
            # determination, not a cryptographic proof of scholarly identity.
            supporting = _bound_document(reference, cache=cache)
            if isinstance(supporting, dict) and supporting.get("test_only") is True:
                raise HumanSourceError("Test-only family evidence cannot enter formal admission")
        versions = set(identity["version_ids"])
        title = canonical_title(identity["title"])
        source_assets = {v["raw_path"] for k, v in source["asset_status"].items()
                         if k in {"markdown", "pdf"} and v["raw_path"]}
        for split, rows in _evidence_inventory(evidence, cache=cache).items():
            for row in rows:
                row_versions = set(row["version_ids"]) | {row["paper_id"]}
                asset = row.get("assets", {}).get("paper", {})
                raw_paths = {asset["path"]} if isinstance(asset, dict) and isinstance(asset.get("path"), str) else set()
                if (versions & row_versions or identity["work_family"] == row["work_family"]
                        or title == canonical_title(row["title"]) or source_assets & raw_paths):
                    raise HumanSourceError(f"Source has a known family/version/title/asset conflict with {split}")


def source_from_record(record, *, provenance, thread, message, family_receipt,
                       allow_offline_fixture=False, field_policy=None):
    """Make one content-addressed source; formal raw bytes are checked by corpus validation."""
    policy = copy.deepcopy(FIELD_POLICY if field_policy is None else field_policy)
    try:
        original = record["reviews"][thread][message]
    except (KeyError, IndexError, TypeError) as exc:
        raise HumanSourceError("Raw review locator is invalid") from exc
    fields = extract_fields(original, policy)
    located = {**provenance, "thread": thread, "message": message, "record_sha256": value_sha256(record)}
    if not isinstance(family_receipt, dict):
        raise HumanSourceError("A family admission receipt is required")
    fixture = family_receipt.get("status") == "offline_fixture"
    title = (record.get("content") or {}).get("title", "")
    while isinstance(title, dict) and set(title) == {"value"}:
        title = title["value"]
    if not isinstance(title, str):
        raise HumanSourceError("Raw source paper title must be text")
    source = {
        "protocol": SOURCE_PROTOCOL, "source_dataset": DATASET, "source_partition": "build",
        "provenance_status": "offline_fixture" if fixture else "raw_train_located",
        "paper_id": record.get("id"), "title": title, "forum_id": record.get("forum"),
        "venue_year": record.get("conference", ""),
        "original_message": copy.deepcopy(original), "fields": fields,
        "field_order": list(fields),
        "field_sha256": {field: text_sha256(text) for field, text in fields.items()},
        "field_policy": policy, "provenance": located,
        "family_receipt": copy.deepcopy(family_receipt),
        "paper_identity": {"paper_id": record.get("id"), "title": title,
                           "work_family": family_receipt.get("family_id"),
                           "version_ids": family_receipt.get("version_ids", [record.get("id")])},
        "asset_status": _asset_metadata(record),
    }
    source["source_id"] = source_id_for(source)
    exported_note_id = original[1].get("id")
    source["note_identity"] = {
        "local_content_derived_id": source["source_id"],
        "official_note_id": None,
        "exported_unverified_id": exported_note_id if isinstance(exported_note_id, str) else None,
        "status": "official_note_not_verified_in_export",
    }
    source["source_sha256"] = value_sha256(source)
    return validate_source(source, allow_offline_fixture=allow_offline_fixture)


def validate_source(source, *, allow_offline_fixture=False, _evidence_cache=None):
    if not isinstance(source, dict) or source.get("protocol") != SOURCE_PROTOCOL:
        raise HumanSourceError(f"Human source requires {SOURCE_PROTOCOL}")
    if {"raw_model_output", "model_identity", "generation_config", "program_version",
        "memory_snapshot_id", "retrieval_provenance"} & set(source):
        raise HumanSourceError("Human source cannot impersonate an AI SpecialistReview identity")
    if source.get("source_dataset") != DATASET or source.get("source_partition") != "build":
        raise HumanSourceError("Only raw OpenReview/train.jsonl build sources are admitted")
    _text(source.get("paper_id"), "source.paper_id")
    fixture = _receipt(source.get("family_receipt"), paper_id=source["paper_id"],
                       allow_offline_fixture=allow_offline_fixture, cache=_evidence_cache)
    expected_status = "offline_fixture" if fixture else "raw_train_located"
    if source.get("provenance_status") != expected_status:
        raise HumanSourceError("Human source provenance and admission identity disagree")
    identity = source.get("paper_identity")
    if (not isinstance(identity, dict) or identity.get("paper_id") != source["paper_id"]
            or identity.get("title") != source.get("title")
            or identity.get("work_family") != source["family_receipt"]["family_id"]):
        raise HumanSourceError("Source paper identity differs from family admission")
    versions = identity.get("version_ids")
    if (not isinstance(versions, list) or source["paper_id"] not in versions
            or any(not isinstance(value, str) or not value.strip() for value in versions)
            or len(versions) != len(set(versions))):
        raise HumanSourceError("Source paper identity requires explicit version IDs including paper_id")
    if versions != source["family_receipt"].get("version_ids", [source["paper_id"]]):
        raise HumanSourceError("Source version identities differ from family receipt")
    if not fixture:
        _text(source.get("title"), "source.title")
    assets = source.get("asset_status")
    if not isinstance(assets, dict) or set(assets) != {"markdown", "pdf", "raw_pdf_version_correct"}:
        raise HumanSourceError("Source must separately record raw paper asset metadata")
    for kind in ("markdown", "pdf"):
        row = assets[kind]
        if not isinstance(row, dict) or set(row) != {"raw_path", "status", "basis"}:
            raise HumanSourceError("Source asset status is malformed")
        raw_path = row["raw_path"]
        if raw_path is not None and not isinstance(raw_path, str):
            raise HumanSourceError("Raw asset path must remain a string or null")
        absent = raw_path is None or not raw_path.strip()
        if (row["status"] != ("missing" if absent else "unresolved")
                or row["basis"] != ("raw_path_absent" if absent else "raw_path_not_verified")):
            raise HumanSourceError("Asset metadata cannot claim verified completeness from a raw path")
    policy = source.get("field_policy")
    if not isinstance(policy, dict) or policy.get("protocol") != FIELD_POLICY["protocol"]:
        raise HumanSourceError("Source field policy must be explicitly frozen")
    if policy.get("sha256") != value_sha256({k: v for k, v in policy.items() if k != "sha256"}):
        raise HumanSourceError("Source field policy hash differs")
    expected_fields = extract_fields(source.get("original_message"), policy)
    if source.get("fields") != expected_fields:
        raise HumanSourceError("Human fields differ from exact original message text")
    order = source.get("field_order")
    if not isinstance(order, list) or len(order) != len(expected_fields) or set(order) != set(expected_fields):
        raise HumanSourceError("Source field_order must identify each admitted original field once")
    if source.get("field_sha256") != {field: text_sha256(text) for field, text in expected_fields.items()}:
        raise HumanSourceError("Human original field hash differs")
    provenance = source.get("provenance")
    if not isinstance(provenance, dict):
        raise HumanSourceError("Raw train provenance is required")
    _text(provenance.get("path"), "source.provenance.path")
    if Path(provenance["path"]).name != "train.jsonl":
        raise HumanSourceError("Raw provenance filename must be train.jsonl")
    for name in ("sha256", "record_sha256"):
        _digest(provenance.get(name), "source.provenance." + name)
    _integer(provenance.get("line"), "source.provenance.line", 1)
    for name in ("thread", "message"):
        _integer(provenance.get(name), "source.provenance." + name)
    if source.get("source_id") != source_id_for(source):
        raise HumanSourceError("Human source_id differs from raw message identity")
    exported_note_id = source["original_message"][1].get("id")
    if source.get("note_identity") != {
        "local_content_derived_id": source["source_id"], "official_note_id": None,
        "exported_unverified_id": exported_note_id if isinstance(exported_note_id, str) else None,
        "status": "official_note_not_verified_in_export",
    }:
        raise HumanSourceError("Missing official note identity must remain explicitly local and unverified")
    if source.get("source_sha256") != value_sha256({k: v for k, v in source.items() if k != "source_sha256"}):
        raise HumanSourceError("Human source content hash differs")
    if not fixture:
        _verify_family_evidence(source, cache=_evidence_cache)
    return copy.deepcopy(source)


def _verify_raw_sources(sources):
    started = time.monotonic()
    bytes_read = lines_read = 0
    trusted = TRUSTED_RAW_TRAIN_PATH
    if trusted is None:
        configured = os.environ.get("AGENTREVIEW_RAW_TRAIN", "").strip()
        if not configured:
            raise HumanSourceError("Host must configure AGENTREVIEW_RAW_TRAIN for formal raw-source verification")
        trusted = Path(os.path.expandvars(configured)).expanduser()
    trusted = Path(trusted).resolve()
    groups = {}
    for source in sources:
        p = source["provenance"]
        if Path(p["path"]).resolve() != trusted:
            raise HumanSourceError("Formal sources must use the host trusted raw train path; renaming a file is insufficient")
        key = (str(Path(p["path"]).resolve()), p["sha256"])
        groups.setdefault(key, {}).setdefault(p["line"], []).append(source)
    for (raw_path, expected_hash), lines in groups.items():
        digest = hashlib.sha256()
        seen = set()
        with Path(raw_path).open("rb") as handle:
            for number, raw in enumerate(handle, 1):
                bytes_read += len(raw)
                lines_read += 1
                digest.update(raw)
                if number not in lines:
                    continue
                record = json.loads(raw)
                # The clean view is not a raw source even if renamed train.jsonl.
                if "sentence_texts" in record:
                    raise HumanSourceError("Derived clean sentence-index records are not raw train")
                locators = {(source["provenance"]["thread"], source["provenance"]["message"]) for source in lines[number]}
                eligible = set()
                for ti, thread in enumerate(record.get("reviews", [])):
                    for mi, message in enumerate(thread):
                        if (isinstance(message, list) and len(message) == 2 and message[0] == "Reviewer"
                                and isinstance(message[1], dict) and "scores" in message[1]):
                            try:
                                extract_fields(message, lines[number][0]["field_policy"])
                            except HumanSourceError:
                                continue
                            eligible.add((ti, mi))
                if locators != eligible:
                    raise HumanSourceError("Corpus must retain every admitted formal Review of each selected paper")
                for source in lines[number]:
                    p = source["provenance"]
                    try:
                        original = record["reviews"][p["thread"]][p["message"]]
                    except (KeyError, IndexError, TypeError) as exc:
                        raise HumanSourceError("Raw message locator does not resolve") from exc
                    if (record.get("id") != source["paper_id"] or value_sha256(record) != p["record_sha256"]
                            or original != source["original_message"]):
                        raise HumanSourceError("Frozen human source differs from raw train locator")
                    raw_title = (record.get("content") or {}).get("title", "")
                    while isinstance(raw_title, dict) and set(raw_title) == {"value"}:
                        raw_title = raw_title["value"]
                    if raw_title != source["title"]:
                        raise HumanSourceError("Source paper title differs from raw train record")
                    if (source.get("forum_id") != record.get("forum")
                            or source.get("venue_year") != record.get("conference", "")):
                        raise HumanSourceError("Source forum/venue metadata differs from raw train record")
                    if _asset_metadata(record) != source["asset_status"]:
                        raise HumanSourceError("Source asset metadata differs from raw train record")
                    if source["field_order"] != list(extract_fields(original, source["field_policy"])):
                        raise HumanSourceError("Human field order differs from raw train record")
                seen.add(number)
        if digest.hexdigest() != expected_hash or seen != set(lines):
            raise HumanSourceError("Raw train bytes or required source lines changed")
    return {"raw_files_scanned": len(groups), "raw_bytes_read": bytes_read,
            "raw_lines_read": lines_read, "raw_scan_seconds": time.monotonic() - started}


def make_corpus(sources, *, admission_receipt, status="admitted", allow_offline_fixture=False):
    sources = list(sources)
    corpus = {"protocol": CORPUS_PROTOCOL, "status": status, "sources": sources,
              "field_policy": copy.deepcopy(sources[0]["field_policy"]) if sources else copy.deepcopy(FIELD_POLICY),
              "admission_receipt": copy.deepcopy(admission_receipt)}
    corpus["corpus_id"] = value_sha256(corpus)
    return validate_corpus(corpus, allow_offline_fixture=allow_offline_fixture)


def validate_corpus(corpus, *, allow_offline_fixture=False, _verification_report=None):
    if isinstance(corpus, VerifiedCorpus):
        result = corpus.as_dict()
        if result["status"] == "offline_fixture" and not allow_offline_fixture:
            raise HumanSourceError("offline_fixture corpus cannot enter a formal experiment")
        if _verification_report is not None:
            _verification_report.update({"reused_verified_object": True, "raw_bytes_read": 0})
        return result
    if not isinstance(corpus, dict) or corpus.get("protocol") != CORPUS_PROTOCOL:
        raise HumanSourceError(f"Human corpus requires {CORPUS_PROTOCOL}")
    fixture = corpus.get("status") == "offline_fixture"
    if fixture and not allow_offline_fixture:
        raise HumanSourceError("offline_fixture corpus cannot enter a formal experiment")
    if corpus.get("status") not in {"admitted", "offline_fixture"}:
        raise HumanSourceError("Corpus is not admitted; pending family audit is not sufficient")
    receipt = corpus.get("admission_receipt")
    evidence_cache = {}
    receipt_fixture = _receipt(receipt, allow_offline_fixture=allow_offline_fixture, cache=evidence_cache)
    if fixture != receipt_fixture:
        raise HumanSourceError("Corpus and admission receipt fixture identities disagree")
    sources = corpus.get("sources")
    if not isinstance(sources, list) or not sources:
        raise HumanSourceError("Human corpus requires a nonempty source list")
    seen = set()
    family_ids = {}
    family_members = {}
    paper_locators = {}
    for source in sources:
        validate_source(source, allow_offline_fixture=allow_offline_fixture, _evidence_cache=evidence_cache)
        if (source["provenance_status"] == "offline_fixture") != fixture:
            raise HumanSourceError("Fixture sources cannot be promoted to an admitted corpus")
        if source["source_id"] in seen:
            raise HumanSourceError("Corpus repeats a source review")
        seen.add(source["source_id"])
        if source["field_policy"] != corpus.get("field_policy"):
            raise HumanSourceError("Corpus sources require one identical field policy")
        family = source["family_receipt"]
        if family["evaluation_identity_sha256"] != receipt["evaluation_identity_sha256"]:
            raise HumanSourceError("Family receipt does not bind this evaluation inventory")
        previous = family_ids.setdefault(source["paper_id"], family["family_id"])
        if previous != family["family_id"]:
            raise HumanSourceError("One source paper has contradictory family identities")
        member = family_members.setdefault(family["family_id"], source["paper_id"])
        if member != source["paper_id"]:
            raise HumanSourceError("Frozen build sampling permits only one paper per resolved family")
        p = source["provenance"]
        locator = (p["sha256"], p["line"], p["record_sha256"])
        if paper_locators.setdefault(source["paper_id"], locator) != locator:
            raise HumanSourceError("One source paper cannot combine different raw train records")
    if receipt.get("source_ids_sha256") != value_sha256(sorted(seen)):
        raise HumanSourceError("Corpus admission does not bind its complete exact source list")
    if corpus.get("corpus_id") != value_sha256({k: v for k, v in corpus.items() if k != "corpus_id"}):
        raise HumanSourceError("Corpus identity differs from frozen content")
    if not fixture:
        report = _verify_raw_sources(sources)
        if _verification_report is not None:
            _verification_report.update(report)
    return copy.deepcopy(corpus)


def load_corpus(path, *, allow_offline_fixture=False):
    return validate_corpus(read_json(path), allow_offline_fixture=allow_offline_fixture)


def verify_corpus(corpus, *, allow_offline_fixture=False):
    if isinstance(corpus, VerifiedCorpus):
        validate_corpus(corpus, allow_offline_fixture=allow_offline_fixture)
        return corpus
    report = {}
    value = validate_corpus(corpus, allow_offline_fixture=allow_offline_fixture, _verification_report=report)
    return VerifiedCorpus(value, _seal=_VERIFIED_SEAL, report=report)


def load_verified_corpus(path, *, allow_offline_fixture=False):
    """One full verification; callers explicitly retain this immutable object."""
    return verify_corpus(read_json(path), allow_offline_fixture=allow_offline_fixture)
