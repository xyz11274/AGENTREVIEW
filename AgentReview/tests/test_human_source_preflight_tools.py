"""Offline negative checks for source evidence preparation tools."""
import json

import pytest

from finalize_human_source_admission import checked
from prepare_human_family_preflight import project, unwrap
from agentreview.research_v2.io import file_sha256


def test_bound_review_support_rejects_changed_bytes_and_extra_identity_keys(tmp_path):
    path = tmp_path / "review-support.json"
    path.write_text(json.dumps({"test_only": False, "decision": "unresolved"}))
    reference = {"path": str(path), "sha256": file_sha256(path)}
    assert checked(reference)["decision"] == "unresolved"
    with pytest.raises(ValueError, match="bytes changed"):
        checked({**reference, "admitted": True})
    path.write_text(json.dumps({"test_only": False, "decision": "passed"}))
    with pytest.raises(ValueError, match="bytes changed"):
        checked(reference)


def test_raw_metadata_projection_keeps_real_identity_and_never_uses_review_body(tmp_path):
    record = {"id": "explicit-source", "conference": "ICLR2025", "content": {
        "title": {"value": "Original title"}, "abstract": {"value": "Original abstract"},
        "authors": {"value": ["A. Author"]}, "pdf": {"value": "/pdf/official-version.pdf"}},
        "reviews": [["Reviewer", {"review": "THIS IS NOT PAPER METADATA"}]]}
    result = project(record, raw_path=tmp_path / "train.jsonl", raw_sha256="a" * 64, line=17)
    assert result["title"] == "Original title"
    assert result["authors"] == ["A. Author"]
    assert result["raw_locator"]["line"] == 17
    assert result["official_pdf_locator"] == "/pdf/official-version.pdf"
    assert "THIS IS NOT PAPER METADATA" not in json.dumps(result)
    # A normal object with more than the literal export wrapper is not unwrapped.
    assert unwrap({"value": "x", "other": "y"}) == {"value": "x", "other": "y"}


def test_quarantine_reselection_removes_all_known_versions_and_checks_support_bytes(tmp_path, monkeypatch):
    import prepare_human_memory_samples as tool
    quotas = [{"conference": f"ICLR {2017+i}", "year": 2017+i,
               "proposed_offline_acceptance_40_quota": 4 if i == 0 else 3,
               "proposed_train_build_125_quota": 10 if i < 8 else 9} for i in range(13)]
    availability = tmp_path / "availability.json"
    availability.write_text(json.dumps({"sampling_plan": {"quotas": quotas}}))
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"files": {"train.jsonl": {"sha256": "a" * 64}}}))
    catalog = tmp_path / "catalog.csv"
    catalog.write_text("explicit synthetic metadata")
    support = tmp_path / "documented-review.json"
    support.write_text(json.dumps({"test_only": False, "reason": "known same work"}))
    quarantine = tmp_path / "quarantine.json"
    quarantine.write_text(json.dumps({"protocol": "human-source-admission-quarantine-v1", "test_only": False,
        "records": [{"paper_id": "blocked", "status": "unresolved", "reason": "Explicit alias ambiguity",
                     "evidence": [{"path": str(support), "sha256": file_sha256(support)}]}]}))
    base_rows = [{"paper_id": pid, "known_family_key": family, "known_component_paper_ids": members,
                  "formal_review_candidates": 1} for pid, family, members in (
                      ("blocked", "work1", ["blocked", "alias"]),
                      ("alias", "work1", ["blocked", "alias"]), ("safe", "work2", ["safe"]))]
    monkeypatch.setattr(tool, "load_catalog", lambda path: [])
    monkeypatch.setattr(tool, "build_planning_pool", lambda *args: {"records": base_rows, "excluded": []})
    observed = []
    def scan(path, rows, policy, **kwargs):
        observed.extend(row["paper_id"] for row in rows)
        return {"raw_source_sha256": "a" * 64, "records": {"safe": {
            "line": 1, "record_sha256": "b" * 64, "features": {"missing_md": False},
            "eligible_review_count": 1, "quarantined_review_count": 0, "max_paragraph_codepoints": 10}}}
    monkeypatch.setattr(tool, "scan_review_features", scan)
    monkeypatch.setattr(tool, "select_provisional_samples", lambda *args: {
        "cohorts": {}, "acceptance_scenario_coverage": {}, "status": "family_audit_pending", "admitted": False})
    args = dict(catalog=catalog, availability=availability, inventory=inventory, raw_train=tmp_path / "train.jsonl",
                manifests={}, allow_planning_pool_revision=True, admission_quarantine=quarantine)
    result = tool.prepare(**args, output_root=tmp_path / "first-output")
    assert observed == ["safe"]
    assert result["admitted"] is False
    support.write_text(json.dumps({"test_only": False, "reason": "changed decision"}))
    with pytest.raises(ValueError, match="supporting bytes changed"):
        tool.prepare(**args, output_root=tmp_path / "second-output")
