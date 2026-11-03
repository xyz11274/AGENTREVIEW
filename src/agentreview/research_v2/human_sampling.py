"""Metadata-only provisional sampling; no family admission or model execution.

Scenario rules must be committed before inspecting review features.  A selected
row remains unusable as a corpus source until a separate family audit admits it.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from .data import canonical_title
from .io import value_sha256

ACCEPTANCE = "offline_acceptance_40"
BUILD = "train_build_125"
FIELD_WHITELIST = (
    "review", "main_review", "strengths", "weaknesses", "questions",
    "limitations", "strength_and_weaknesses", "strengths_and_weaknesses",
    "clarity,_quality,_novelty_and_reproducibility", "needs_ethics_review",
)
SCENARIO_MINIMA = (
    ("missing_md", 10), ("single_field", 6), ("multi_field", 6),
    ("unicode", 8), ("long_paragraph", 8),
    ("boundary_whitespace", 8), ("paragraph_separator", 8),
)


def stratum_key(row):
    return f"{row['conference']}|{int(row['year'])}"


def load_catalog(path):
    with Path(path).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    ids = [row["id"] for row in rows]
    if any(not isinstance(pid, str) or not pid.strip() for pid in ids) or len(ids) != len(set(ids)):
        raise ValueError("Catalog requires unique nonempty paper IDs")
    return rows


def normalize_planning_manifest(document, *, scope, catalog_rows):
    """Normalize checked-in identity-only legacy inventories without admitting them.

    Old development manifests list IDs by split; CoCo manifests omit titles.
    Resolve those metadata fields from the audited catalog, retaining only known
    links. This is a quarantine inventory, never a research-family resolution.
    """
    catalog = {row["id"]: row for row in catalog_rows}
    if isinstance(document, dict) and "splits" in document:
        split_key = {"build": "canonical_review_corpus", "static": "evolution_static",
                     "rotating": "evolution_rotating_pool"}.get(scope.rsplit("/", 1)[-1])
        if split_key is None or split_key not in document["splits"]:
            raise ValueError("Legacy identity inventory requires an explicit recognized split")
        section = document["splits"][split_key]
        ids = section.get("paper_ids")
        if not isinstance(ids, list) or section.get("count") != len(ids):
            raise ValueError("Legacy identity inventory count differs")
        records = [{"paper_id": pid, "source_partition": scope.rsplit("/", 1)[-1]} for pid in ids]
    else:
        records = document.get("records") if isinstance(document, dict) else document
    if not isinstance(records, list):
        raise ValueError("Protected inventory must have actual identity rows")
    result = []
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get("paper_id"), str):
            raise ValueError("Protected inventory identity is malformed")
        pid = row["paper_id"]
        known = catalog.get(pid, {})
        result.append({**row, "title": row.get("title") or known.get("title", "")})
    return {"records": result}


def default_sampling_policy(quotas, *, seed="human-memory-sampling-v1", scenario_minima=None):
    """Return a serializable policy to freeze *before* scanning raw features."""
    if not quotas or any(
        set(counts) != {ACCEPTANCE, BUILD}
        or any(type(v) is not int or v < 0 for v in counts.values())
        for counts in quotas.values()
    ):
        raise ValueError("Both cohort quotas must be explicit nonnegative integers")
    requirements = list(SCENARIO_MINIMA if scenario_minima is None else scenario_minima)
    valid_features = {name for name, _ in SCENARIO_MINIMA}
    if (len({name for name, _ in requirements}) != len(requirements)
            or any(name not in valid_features or type(n) is not int or n < 0
                   for name, n in requirements)):
        raise ValueError("Scenario requirements require unique known features and integer minima")
    return {
        "protocol": "human-memory-sampling-policy-v1", "seed": seed,
        "quotas": {key: dict(quotas[key]) for key in sorted(quotas)},
        "field_whitelist": list(FIELD_WHITELIST),
        "scenario_priority": [{"feature": name, "minimum_papers": n} for name, n in requirements],
        "long_paragraph_codepoints": 1024,
        "paragraph_separator_regex": r"\r?\n[ \t]*\r?\n",
        "feature_definitions": {
            "missing_md": "Either of the two Markdown files was not nonempty in the catalog stat audit.",
            "single_field": "At least one eligible scored Reviewer message has exactly one nonempty allowed value field.",
            "multi_field": "At least one eligible scored Reviewer message has two or more nonempty allowed value fields.",
            "unicode": "An eligible original value string contains a codepoint greater than127.",
            "long_paragraph": "An original paragraph between the frozen literal separators exceeds1024 codepoints.",
            "boundary_whitespace": "An original value field has leading or trailing whitespace.",
            "paragraph_separator": "An original value field contains the frozen blank-line separator.",
        },
        "ranking": "SHA256(UTF8(seed + NUL + purpose + NUL + stratum + NUL + known_family_key + NUL + paper_id)); tie by paper_id",
        "scenario_algorithm": (
            "Process scenario_priority in order. Until its minimum is met, consider only unselected "
            "known families satisfying that feature and a nonfull stratum. Prefer the stratum with "
            "the greatest initial feature-support fraction, then greatest remaining quota, then "
            "stratum lexicographic order; choose its lowest stable hash. Update all coverage counters. "
            "Then fill each remaining acceptance quota by stable hash. Remove all selected known "
            "families globally before selecting build by its per-stratum stable hashes. Fail rather "
            "than hand-replace if a quota/minimum cannot be met."
        ),
        "family_boundary": "known_family_key is an identity/title/path proxy, not a completed research-family identity; every output remains family_audit_pending and admitted=false",
    }


def build_planning_pool(catalog_rows, protected_manifests):
    """Reproduce the conservative audited pool, including test-family proxies.

    ``protected_manifests`` maps scope names to identity rows (or manifest
    dictionaries).  Build/history records link identities but are not themselves
    mandatory evaluation exclusions. No referenced paper assets are opened.
    """
    ids = [row["id"] for row in catalog_rows]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate catalog paper ID")
    parents, indices = {}, {key: {} for key in ("id", "title", "path", "family", "content", "normalized_content")}

    def find(node):
        parents.setdefault(node, node)
        if parents[node] != node:
            parents[node] = find(parents[node])
        return parents[node]

    def link(node, key, value):
        if not value:
            return
        if value in indices[key]:
            a, b = find(node), find(indices[key][value])
            if a != b:
                parents[max(a, b)] = min(a, b)
        else:
            indices[key][value] = node

    for row in catalog_rows:
        node = "paper:" + row["id"]
        find(node)
        link(node, "id", row["id"])
        link(node, "title", canonical_title(row.get("title")))
        link(node, "path", row.get("mapped_MD_path"))
        link(node, "path", row.get("MD_path"))
        link(node, "path", row.get("PDF_path"))
    scope_nodes = defaultdict(list)
    for scope, manifest in sorted(protected_manifests.items()):
        rows = manifest["records"] if isinstance(manifest, dict) else manifest
        for index, row in enumerate(rows):
            node = f"metadata:{scope}:{index}"
            find(node)
            link(node, "id", row["paper_id"])
            link(node, "title", canonical_title(row.get("title")))
            link(node, "family", row.get("work_family"))
            link(node, "content", row.get("content_sha256"))
            link(node, "normalized_content", row.get("normalized_content_sha256"))
            asset = row.get("assets", {}).get("paper")
            if isinstance(asset, dict):
                link(node, "path", asset.get("path"))
            for version in row.get("version_ids", []):
                link(node, "id", version)
            scope_nodes[scope].append(node)
    component_scopes, component_ids = defaultdict(set), defaultdict(list)
    for scope, nodes in scope_nodes.items():
        for node in nodes:
            component_scopes[find(node)].add(scope)
    for row in catalog_rows:
        component_ids[find("paper:" + row["id"])].append(row["id"])
    test_components = {find("paper:" + row["id"]) for row in catalog_rows if row.get("test_line")}
    # Unknown/new inventory names must fail closed as evaluation material.
    # Previously only three suffixes counted, silently ignoring original/CoCo
    # inventories or a newly named evaluation partition.
    evaluation_scopes = set()
    for scope, manifest in protected_manifests.items():
        if scope == "historical-exposure":
            continue
        if scope.endswith("/build"):
            rows = manifest["records"] if isinstance(manifest, dict) else manifest
            if any(row.get("source_partition") != "build" for row in rows):
                raise ValueError("A build scope must bind actual declared build records; renaming evaluation is insufficient")
            continue
        evaluation_scopes.add(scope)
    records, excluded = [], []
    for row in catalog_rows:
        if not row.get("train_line") or int(row.get("train_reviewer_scored_candidates") or 0) <= 0:
            continue
        component = find("paper:" + row["id"])
        reasons = []
        if component_scopes[component] & evaluation_scopes:
            reasons.append("current_evaluation_known_link")
        if component in test_components:
            reasons.append("openreview_test_known_link")
        if not canonical_title(row.get("title")):
            reasons.append("missing_title_pending_identity")
        if reasons:
            excluded.append({"paper_id": row["id"], "reasons": reasons})
            continue
        records.append({
            "paper_id": row["id"], "title": row["title"],
            "conference": row["conference"], "year": int(row["year"]),
            "stratum": stratum_key(row), "line": int(row["train_line"]),
            "formal_review_candidates": int(row["train_reviewer_scored_candidates"]),
            "missing_md": not (str(row.get("mapped_md_content_nonempty")) == "1"
                                   and str(row.get("mapped_md_no_appendix_nonempty")) == "1"),
            "known_family_key": "proxy-" + value_sha256(sorted(component_ids[component])),
            "known_component_paper_ids": sorted(component_ids[component]),
            "historical_or_build_scopes": sorted(component_scopes[component]),
            "family_audit_status": "family_audit_pending", "admitted": False,
        })
    return {"records": sorted(records, key=lambda r: r["paper_id"]),
            "excluded": sorted(excluded, key=lambda r: r["paper_id"]),
            "family_audit_status": "family_audit_pending", "admitted": False}


def _review_fields(payload, whitelist):
    value = payload.get("value")
    if not isinstance(value, dict):
        return [], ["missing_value_object"]
    fields, unknown = [], []
    for key, text in value.items():
        if key not in whitelist:
            unknown.append(key)
            continue
        path = "value." + key
        if isinstance(text, dict) and set(text) == {"value"}:
            text, path = text["value"], path + ".value"
        if not isinstance(text, str):
            unknown.append(key + ":non_string")
        elif text.strip():
            fields.append((path, text))
    return fields, unknown


def scan_review_features(raw_path, pool_rows, policy, *, expected_sha256=None):
    """Stream original train messages; never infer content features from year.

    Unknown value fields quarantine that message. Independent summary fields are
    deliberately ignored. Witnesses contain positions/digests, never body text.
    """
    by_id = {row["paper_id"]: row for row in pool_rows}
    if len(by_id) != len(pool_rows):
        raise ValueError("Duplicate planning pool paper ID")
    features, source_hash = {}, hashlib.sha256()
    whitelist = set(policy["field_whitelist"])
    if whitelist != set(FIELD_WHITELIST) or len(policy["field_whitelist"]) != len(FIELD_WHITELIST):
        raise ValueError("Sampling must use the complete frozen verified field whitelist")
    if policy["paragraph_separator_regex"] != r"\r?\n[ \t]*\r?\n" or policy["long_paragraph_codepoints"] != 1024:
        raise ValueError("Feature definitions differ from the frozen literal scenario policy")
    separator = re.compile(policy["paragraph_separator_regex"])
    for forbidden in ("summary", "summary_of_the_paper"):
        if forbidden in whitelist:
            raise ValueError("Unverified summary fields cannot enter sampling features")
    with Path(raw_path).open("rb") as stream:
        for line_number, line in enumerate(stream, 1):
            source_hash.update(line)
            raw = json.loads(line)
            pid = raw.get("id")
            if pid not in by_id:
                continue
            row = by_id[pid]
            if pid in features or row["line"] != line_number:
                raise ValueError(f"Source record identity/line mismatch: {pid}")
            if raw.get("conference") != row["conference"]:
                raise ValueError(f"Source conference differs from catalog: {pid}")
            flags = {name: False for name, _ in SCENARIO_MINIMA}
            flags["missing_md"] = row["missing_md"]
            witnesses, field_counts = {}, Counter()
            scored = eligible = quarantined = 0
            unknown_fields, max_paragraph = Counter(), 0
            for thread_index, thread in enumerate(raw.get("reviews", [])):
                for message_index, message in enumerate(thread):
                    if not (isinstance(message, list) and len(message) == 2
                            and message[0] == "Reviewer" and isinstance(message[1], dict)
                            and "scores" in message[1]):
                        continue
                    scored += 1
                    fields, unknown = _review_fields(message[1], whitelist)
                    if unknown or not fields:
                        quarantined += 1
                        unknown_fields.update(unknown or ["empty_allowed_body"])
                        continue
                    eligible += 1
                    field_counts[len(fields)] += 1
                    flags["single_field"] |= len(fields) == 1
                    flags["multi_field"] |= len(fields) >= 2
                    field_trait = "single_field" if len(fields) == 1 else "multi_field"
                    if field_trait not in witnesses:
                        witnesses[field_trait] = {
                            "thread": thread_index, "message": message_index,
                            "nonempty_allowed_fields": [path for path, _ in fields],
                        }
                    for path, text in fields:
                        paragraphs = separator.split(text)
                        longest = max(map(len, paragraphs), default=0)
                        max_paragraph = max(max_paragraph, longest)
                        traits = {
                            "unicode": any(ord(char) > 127 for char in text),
                            "long_paragraph": longest > policy["long_paragraph_codepoints"],
                            "boundary_whitespace": text != text.strip(),
                            "paragraph_separator": bool(separator.search(text)),
                        }
                        for trait, present in traits.items():
                            flags[trait] |= present
                            if present and trait not in witnesses:
                                witnesses[trait] = {
                                    "thread": thread_index, "message": message_index,
                                    "field": path, "field_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                                    "codepoints": len(text),
                                }
            if scored != row["formal_review_candidates"]:
                raise ValueError(f"Formal review count differs from catalog: {pid}")
            features[pid] = {
                "paper_id": pid, "line": line_number,
                "record_sha256": value_sha256(raw), "features": flags,
                "scored_review_count": scored, "eligible_review_count": eligible,
                "quarantined_review_count": quarantined,
                "unknown_value_fields": dict(sorted(unknown_fields.items())),
                "nonempty_field_count_histogram": {str(k): v for k, v in sorted(field_counts.items())},
                "max_paragraph_codepoints": max_paragraph, "feature_witnesses": witnesses,
            }
    digest = source_hash.hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("Raw train file differs from its audited SHA-256")
    if set(features) != set(by_id):
        raise ValueError("Planning catalog contains records absent from raw train")
    return {"raw_source_sha256": digest, "policy_sha256": value_sha256(policy), "records": features}


def stable_sample_key(row, purpose, policy):
    value = "\0".join((policy["seed"], purpose, row["stratum"],
                        row["known_family_key"], row["paper_id"]))
    return hashlib.sha256(value.encode("utf-8")).hexdigest(), row["paper_id"]


def select_provisional_samples(pool_rows, feature_scan, policy):
    """Scenario-first deterministic selection; every returned row is pending."""
    if feature_scan["policy_sha256"] != value_sha256(policy):
        raise ValueError("Features were measured under a different frozen policy")
    rows = {row["paper_id"]: row for row in pool_rows}
    if len(rows) != len(pool_rows) or set(rows) != set(feature_scan["records"]):
        raise ValueError("Features and planning pool identities differ")
    features = feature_scan["records"]
    # A message with an unknown field is isolated, never silently imported. A
    # paper with no eligible message cannot supply this new human source mode.
    usable = [r for r in rows.values() if features[r["paper_id"]]["eligible_review_count"] > 0]
    used_families, selected, coverage = set(), {ACCEPTANCE: [], BUILD: []}, Counter()
    quotas = policy["quotas"]
    if any(row["stratum"] not in quotas for row in usable):
        raise ValueError("Planning row belongs to an unregistered stratum")
    remaining = {key: counts[ACCEPTANCE] for key, counts in quotas.items()}
    grouped = {key: sorted([r for r in usable if r["stratum"] == key],
                           key=lambda r: stable_sample_key(r, ACCEPTANCE, policy)) for key in quotas}
    support = {key: Counter(name for r in rr for name, present in features[r["paper_id"]]["features"].items() if present)
               for key, rr in grouped.items()}

    def available(key, trait=None):
        return [r for r in grouped[key] if r["known_family_key"] not in used_families
                and (trait is None or features[r["paper_id"]]["features"][trait])]

    def take(row, purpose, reason):
        family = row["known_family_key"]
        if family in used_families:
            raise ValueError("Known family selected more than once")
        used_families.add(family)
        selected[purpose].append({**row, "family_audit_status": "family_audit_pending",
                                  "admitted": False, "selection_reason": reason,
                                  "stable_hash": stable_sample_key(row, purpose, policy)[0],
                                  "observed_features": features[row["paper_id"]]})
        if purpose == ACCEPTANCE:
            remaining[row["stratum"]] -= 1
            coverage.update(name for name, present in features[row["paper_id"]]["features"].items() if present)

    for requirement in policy["scenario_priority"]:
        trait, minimum = requirement["feature"], requirement["minimum_papers"]
        while coverage[trait] < minimum:
            options = [key for key in quotas if remaining[key] > 0 and available(key, trait)]
            if not options:
                raise ValueError(f"Frozen scenario minimum is infeasible: {trait}={minimum}")
            key = min(options, key=lambda k: (-support[k][trait] / len(grouped[k]), -remaining[k], k))
            take(available(key, trait)[0], ACCEPTANCE, "scenario:" + trait)
    for key in sorted(quotas):
        while remaining[key] > 0:
            options = available(key)
            if not options:
                raise ValueError(f"Acceptance quota lacks distinct known families: {key}")
            take(options[0], ACCEPTANCE, "stratum_hash_fill")
    for key in sorted(quotas):
        ordered = sorted([r for r in usable if r["stratum"] == key], key=lambda r: stable_sample_key(r, BUILD, policy))
        count = 0
        for row in ordered:
            if count == quotas[key][BUILD]:
                break
            if row["known_family_key"] not in used_families:
                take(row, BUILD, "stratum_hash")
                count += 1
        if count != quotas[key][BUILD]:
            raise ValueError(f"Build quota lacks distinct known families: {key}")
    selected_ids = [r["paper_id"] for cohort in selected.values() for r in cohort]
    if len(set(selected_ids)) != len(selected_ids):
        raise ValueError("Cohorts are not paper disjoint")
    return {
        "protocol": "human-memory-provisional-samples-v1", "status": "family_audit_pending",
        "admitted": False, "formal_corpus": False,
        "policy_sha256": value_sha256(policy), "raw_source_sha256": feature_scan["raw_source_sha256"],
        "cohorts": {purpose: sorted(rr, key=lambda r: (r["stratum"], r["stable_hash"], r["paper_id"]))
                    for purpose, rr in selected.items()},
        "acceptance_scenario_coverage": dict(sorted(coverage.items())),
        "known_family_disjoint": True,
        "research_family_disjoint": "pending_independent_family_audit",
        "admission_blockers": ["Full train/evaluation research-family evidence is incomplete.",
                               "A provisional sample is never an admitted SourceCorpus.",
                               "Resolve family conflicts and record any deterministic replacements before formal freeze."],
    }
