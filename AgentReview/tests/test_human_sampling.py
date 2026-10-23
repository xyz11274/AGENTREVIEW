"""Offline sampling contracts with synthetic records; no model or GPU use."""
import copy
import csv
import json

import pytest

from agentreview.research_v2.human_sampling import (
    ACCEPTANCE, BUILD, build_planning_pool, default_sampling_policy,
    scan_review_features, select_provisional_samples, stable_sample_key,
    normalize_planning_manifest,
)
from agentreview.research_v2.io import file_sha256, value_sha256


def catalog_row(pid, line, *, conference="ICLR 2020", title=None, missing_md=False):
    return {"id": pid, "title": title or "Study " + pid, "conference": conference,
            "year": "2020", "train_line": str(line), "test_line": "",
            "train_reviewer_scored_candidates": "1", "mapped_MD_path": "md/" + pid,
            "mapped_md_content_nonempty": "0" if missing_md else "1",
            "mapped_md_no_appendix_nonempty": "0" if missing_md else "1"}


def raw_record(row, fields=None):
    return {"id": row["id"], "conference": row["conference"],
            "content": {"title": row["title"]},
            "reviews": [[["Reviewer", {"scores": {"Overall": 6},
                                        "value": fields or {"review": "Original human review."}}]]],
            "metareview": []}


def write_raw(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def policy_for(pool, acceptance=1, build=1, requirements=()):
    return default_sampling_policy({row["stratum"]: {ACCEPTANCE: acceptance, BUILD: build}
                                    for row in pool}, scenario_minima=requirements)


def test_known_version_title_and_test_asset_components_are_excluded():
    rows = [catalog_row("version", 1), catalog_row("title", 2, title="Protected Study"),
            catalog_row("asset", 3), catalog_row("safe", 4)]
    test = catalog_row("test-only", 0)
    test.update(train_line="", test_line="1", mapped_MD_path=rows[2]["mapped_MD_path"])
    pool = build_planning_pool(rows + [test], {
        "paired/static": {"records": [{"paper_id": "protected", "title": "Protected Study",
                                        "version_ids": ["protected", "version"], "work_family": "family"}]}})
    assert [r["paper_id"] for r in pool["records"]] == ["safe"]
    assert {r["paper_id"] for r in pool["excluded"]} == {"version", "title", "asset"}
    assert pool["admitted"] is False


def test_unknown_evaluation_scope_and_shared_assets_are_protected():
    rows = [catalog_row("protected", 1), catalog_row("asset-linked", 2), catalog_row("safe", 3)]
    pool = build_planning_pool(rows, {"new-evaluation-name-without-standard-suffix": {"records": [
        {"paper_id": "protected", "title": "Different metadata", "version_ids": ["protected"],
         "assets": {"paper": {"path": rows[1]["mapped_MD_path"]}}}]}})
    assert [row["paper_id"] for row in pool["records"]] == ["safe"]
    assert {row["paper_id"] for row in pool["excluded"]} == {"protected", "asset-linked"}


def test_shared_scoring_reference_file_is_not_a_paper_family_link():
    rows = [catalog_row("candidate", 1)]
    common = {"coco_reference": {"path": "shared-reference-database.json"}}
    pool = build_planning_pool(rows, {
        "other/build": {"records": [{"paper_id": "candidate", "title": "Candidate", "source_partition": "build", "assets": common}]},
        "evaluation": {"records": [{"paper_id": "evaluation-only", "title": "Different work", "assets": common}]},
    })
    assert [row["paper_id"] for row in pool["records"]] == ["candidate"]


def test_legacy_split_and_coco_identity_inventories_are_normalized_without_admission():
    rows = [catalog_row("p", 1)]
    old = {"splits": {"evolution_static": {"count": 1, "paper_ids": ["p"]}}}
    normalized = normalize_planning_manifest(old, scope="original/static", catalog_rows=rows)
    assert normalized == {"records": [{"paper_id": "p", "title": "Study p", "source_partition": "static"}]}
    assert build_planning_pool(rows, {"original/static": normalized})["records"] == []
    coco = normalize_planning_manifest({"records": [{"paper_id": "p", "path": "asset.json"}]},
                                       scope="original/coco_1300", catalog_rows=rows)
    assert coco["records"][0]["title"] == "Study p"
    old["splits"]["evolution_static"]["count"] = 2
    with pytest.raises(ValueError, match="count differs"):
        normalize_planning_manifest(old, scope="original/static", catalog_rows=rows)


def test_evaluation_inventory_cannot_be_hidden_by_naming_scope_build():
    with pytest.raises(ValueError, match="renaming evaluation"):
        build_planning_pool([catalog_row("p", 1)], {"fraud/build": {"records": [
            {"paper_id": "p", "source_partition": "sealed_test"}]}})


def test_features_use_actual_value_strings_and_quarantine_unknown_fields(tmp_path):
    rows = [catalog_row("old-unicode", 1), catalog_row("new-ascii", 2), catalog_row("unknown", 3)]
    records = [raw_record(rows[0], {"review": " \u03b2" + "x" * 1025 + "\n\nsecond\t"}),
               raw_record(rows[1], {"strengths": "Plain ASCII.", "questions": "Why?"}),
               raw_record(rows[2], {"mystery": "unknown original"})]
    # Neither summaries nor Author messages may manufacture coverage features.
    records[1]["reviews"][0][0][1]["summary_of_the_paper"] = "\u03b2" * 2000
    records[1]["reviews"][0].append(["Author", {"value": {"review": "\u03b2\n\n "}}])
    path = write_raw(tmp_path / "raw.jsonl", records)
    pool = build_planning_pool(rows, {})["records"]
    policy = policy_for(pool)
    result = scan_review_features(path, pool, policy, expected_sha256=file_sha256(path))
    old, new, unknown = (result["records"][r["id"]] for r in rows)
    assert all(old["features"][k] for k in ["unicode", "long_paragraph", "boundary_whitespace", "paragraph_separator", "single_field"])
    assert new["features"]["multi_field"] and not new["features"]["unicode"]
    assert unknown["quarantined_review_count"] == 1 and unknown["eligible_review_count"] == 0
    assert unknown["unknown_value_fields"] == {"mystery": 1}
    assert old["feature_witnesses"]["unicode"]["field"] == "value.review"
    assert "\u03b2" not in json.dumps(old["feature_witnesses"], ensure_ascii=False)
    assert old["record_sha256"] == value_sha256(records[0])


def test_feature_scan_rejects_changed_source_line_and_file_identity(tmp_path):
    rows = [catalog_row("one", 1), catalog_row("two", 2)]
    path = write_raw(tmp_path / "raw.jsonl", [raw_record(r) for r in rows])
    pool = build_planning_pool(rows, {})["records"]
    policy = policy_for(pool)
    with pytest.raises(ValueError, match="SHA-256"):
        scan_review_features(path, pool, policy, expected_sha256="0" * 64)
    pool[0]["line"] = 9
    with pytest.raises(ValueError, match="line mismatch"):
        scan_review_features(path, pool, policy)


def test_scenario_filter_precedes_hash_selection_and_unknown_is_never_admitted(tmp_path):
    rows = [catalog_row("a", 1), catalog_row("b", 2)]
    pool = build_planning_pool(rows, {})["records"]
    policy = policy_for(pool, requirements=[("unicode", 1)])
    higher = max(pool, key=lambda r: stable_sample_key(r, ACCEPTANCE, policy))["paper_id"]
    path = write_raw(tmp_path / "raw.jsonl", [raw_record(r, {"review": "\u03b2" if r["id"] == higher else "ASCII"}) for r in rows])
    features = scan_review_features(path, pool, policy)
    result = select_provisional_samples(pool, features, policy)
    assert result["cohorts"][ACCEPTANCE][0]["paper_id"] == higher
    assert result["cohorts"][ACCEPTANCE][0]["selection_reason"] == "scenario:unicode"
    assert result["status"] == "family_audit_pending" and not result["admitted"]
    assert not result["formal_corpus"]
    assert all(not r["admitted"] for cohort in result["cohorts"].values() for r in cohort)
    shuffled = select_provisional_samples(list(reversed(pool)), features, policy)
    assert shuffled == result
    changed = copy.deepcopy(policy)
    changed["seed"] += "changed"
    with pytest.raises(ValueError, match="different frozen policy"):
        select_provisional_samples(pool, features, changed)


def test_known_families_are_globally_disjoint_even_across_strata(tmp_path):
    rows = [catalog_row("first", 1, title="Same Work"),
            catalog_row("second", 2, title="same work", conference="NeurIPS 2020"),
            catalog_row("third", 3), catalog_row("fourth", 4, conference="NeurIPS 2020"),
            catalog_row("fifth", 5), catalog_row("sixth", 6, conference="NeurIPS 2020")]
    path = write_raw(tmp_path / "raw.jsonl", [raw_record(r) for r in rows])
    pool = build_planning_pool(rows, {})["records"]
    policy = policy_for(pool)
    result = select_provisional_samples(pool, scan_review_features(path, pool, policy), policy)
    selected = [r for rr in result["cohorts"].values() for r in rr]
    assert len(selected) == len({r["known_family_key"] for r in selected}) == 4
    assert len({"first", "second"} & {r["paper_id"] for r in selected}) <= 1


def test_impossible_scenario_and_family_capacity_fail_explicitly(tmp_path):
    rows = [catalog_row("one", 1), catalog_row("two", 2)]
    path = write_raw(tmp_path / "raw.jsonl", [raw_record(r) for r in rows])
    pool = build_planning_pool(rows, {})["records"]
    policy = policy_for(pool, requirements=[("unicode", 1)])
    with pytest.raises(ValueError, match="scenario minimum is infeasible"):
        select_provisional_samples(pool, scan_review_features(path, pool, policy), policy)
    policy = policy_for(pool, acceptance=2, build=1)
    with pytest.raises(ValueError, match="Build quota"):
        select_provisional_samples(pool, scan_review_features(path, pool, policy), policy)


def test_launcher_freezes_rules_then_materializes_repeatable_pending_40_125(tmp_path):
    from prepare_human_memory_samples import prepare
    rows = []
    quotas = []
    for group in range(13):
        conference = f"Fixture{group:02d} 2020"
        quotas.append({"conference": conference, "year": 2020,
                       "proposed_offline_acceptance_40_quota": 4 if group == 0 else 3,
                       "proposed_train_build_125_quota": 10 if group < 8 else 9})
        for index in range(16):
            rows.append(catalog_row(f"g{group}-p{index}", len(rows) + 1,
                                    conference=conference, missing_md=group >= 8))
    raw = write_raw(tmp_path / "train.jsonl", [raw_record(r, {
        "review": " \u03b2" + "x" * 1025 + "\n\nend ",
        **({"questions": "Why?"} if i % 2 else {}),
    }) for i, r in enumerate(rows)])
    catalog = tmp_path / "catalog.csv"
    with catalog.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    availability = tmp_path / "availability.json"
    availability.write_text(json.dumps({"sampling_plan": {"quotas": quotas}}))
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"files": {"train.jsonl": {"sha256": file_sha256(raw)}}}))
    root = tmp_path / "samples"
    args = dict(catalog=catalog, availability=availability, inventory=inventory,
                raw_train=raw, output_root=root, manifests={})
    result = prepare(**args)
    assert {k: len(v) for k, v in result["cohorts"].items()} == {ACCEPTANCE: 40, BUILD: 125}
    assert result["acceptance_scenario_coverage"]["missing_md"] >= 10
    assert result["feature_audit"]["quarantined_review_count"] == 0
    assert prepare(**args) == result
    before = (root / "sampling-policy.json").read_bytes()
    raw.write_text(raw.read_text() + "\n")
    with pytest.raises((ValueError, json.JSONDecodeError)):
        prepare(**args)
    assert (root / "sampling-policy.json").read_bytes() == before
