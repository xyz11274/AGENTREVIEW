import copy
import json
import tempfile
import unittest
from pathlib import Path

from agentreview.research_v2.human_review_source import (
    HumanSourceError, FIELD_POLICY, extract_fields, load_corpus, make_corpus,
    source_from_record, text_sha256, validate_corpus, validate_source,
)
from agentreview.research_v2.io import file_sha256, value_sha256


def fixture_source(text="  Original human text.\n\nSecond paragraph.  ", *, paper_id="p", fields=None):
    record = {"id": paper_id, "content": {"title": "Human source paper " + paper_id},
              "conference": "ICLR_2020", "reviews": [[["Reviewer", {
                  "scores": {"Overall": 4}, "summary_of_the_paper": "DO NOT INDEX THIS",
                  "value": fields if fields is not None else {"review": text}}]]]}
    receipt = {"protocol": "human-family-admission-v1", "status": "offline_fixture", "test_only": True,
               "paper_id": paper_id, "family_id": "family-" + paper_id,
               "evaluation_identity_sha256": "b" * 64, "unresolved": [], "conflicts": []}
    return source_from_record(record, provenance={"path": "/fixture/train.jsonl", "sha256": "a" * 64, "line": 1},
                              thread=0, message=0, family_receipt=receipt, allow_offline_fixture=True)


def fixture_corpus(sources):
    receipt = {"protocol": "human-corpus-admission-v1", "status": "offline_fixture", "test_only": True,
               "evaluation_identity_sha256": "b" * 64, "unresolved": [], "conflicts": [],
               "source_ids_sha256": value_sha256(sorted(s["source_id"] for s in sources))}
    return make_corpus(sources, admission_receipt=receipt, status="offline_fixture", allow_offline_fixture=True)


class HumanReviewSourceTest(unittest.TestCase):
    def test_exact_human_text_and_full_original_message_are_separate(self):
        text = "\r\n  原文 e\u0301 🧪\n\n unchanged.  "
        source = fixture_source(text)
        self.assertEqual(source["fields"], {"value.review": text})
        self.assertEqual(source["field_sha256"]["value.review"], text_sha256(text))
        self.assertEqual(source["original_message"][1]["summary_of_the_paper"], "DO NOT INDEX THIS")
        self.assertNotIn("summary_of_the_paper", source["fields"])
        self.assertNotIn("model_identity", source)
        self.assertEqual(source["asset_status"]["markdown"]["status"], "missing")

    def test_raw_asset_paths_do_not_imply_verified_paper_completeness(self):
        source = fixture_source()
        source["asset_status"]["markdown"] = {"raw_path": "/unverified/paper.md", "status": "present", "basis": "path_exists"}
        source["source_sha256"] = value_sha256({k: v for k, v in source.items() if k != "source_sha256"})
        with self.assertRaisesRegex(HumanSourceError, "verified completeness"):
            validate_source(source, allow_offline_fixture=True)

    def test_author_discussion_and_summary_only_are_not_formal_reviews(self):
        for message in (["Author", {"scores": {}, "value": {"review": "Author reply"}}],
                        ["Reviewer", {"value": {"review": "Discussion"}}],
                        ["PC", {"scores": {}, "value": {"review": "Meta"}}],
                        ["Reviewer", {"scores": {}, "summary_of_the_paper": "Only summary", "value": {}}]):
            with self.subTest(message=message), self.assertRaises(HumanSourceError):
                extract_fields(message)

    def test_clean_indices_unknown_fields_and_whitespace_are_not_body(self):
        for fields in ({"review": [1, 2]}, {"review": " \n\t"}, {"summary_of_the_paper": "Unknown"}, {"rebuttal": "Reply"}):
            with self.subTest(fields=fields), self.assertRaises(HumanSourceError):
                fixture_source(fields=fields)
        source = fixture_source(fields={"review": {"value": "Exact wrapper text"}})
        self.assertEqual(source["fields"], {"value.review.value": "Exact wrapper text"})

    def test_fake_raw_field_content_cannot_be_rehashed_into_human_source(self):
        source = fixture_source()
        source["fields"]["value.review"] = "AI rewritten prose"
        source["field_sha256"]["value.review"] = text_sha256("AI rewritten prose")
        source["source_sha256"] = value_sha256({k: v for k, v in source.items() if k != "source_sha256"})
        with self.assertRaisesRegex(HumanSourceError, "exact original"):
            validate_source(source, allow_offline_fixture=True)
        human = fixture_source()
        human["raw_model_output"] = human["fields"]["value.review"]
        with self.assertRaisesRegex(HumanSourceError, "impersonate"):
            validate_source(human, allow_offline_fixture=True)

    def test_fixture_requires_opt_in_and_cannot_be_promoted(self):
        source = fixture_source()
        corpus = fixture_corpus([source])
        with self.assertRaisesRegex(HumanSourceError, "test-only"):
            validate_source(source)
        with self.assertRaisesRegex(HumanSourceError, "formal experiment"):
            validate_corpus(corpus)
        corpus["status"] = "admitted"
        corpus["corpus_id"] = value_sha256({k: v for k, v in corpus.items() if k != "corpus_id"})
        with self.assertRaisesRegex(HumanSourceError, "fixture identities"):
            validate_corpus(corpus, allow_offline_fixture=True)

    def test_dataset_split_family_conflicts_and_changed_inventory_are_rejected(self):
        for mutation in (lambda s: s.update(source_dataset="OpenReview/test.jsonl"),
                         lambda s: s.update(source_partition="static"),
                         lambda s: s["family_receipt"].update(unresolved=["version unknown"]),
                         lambda s: s["family_receipt"].update(conflicts=["evaluation paper"])):
            source = fixture_source()
            mutation(source)
            with self.assertRaises(HumanSourceError):
                validate_source(source, allow_offline_fixture=True)
        corpus = fixture_corpus([fixture_source()])
        corpus["admission_receipt"]["source_ids_sha256"] = "f" * 64
        with self.assertRaisesRegex(HumanSourceError, "complete exact source list"):
            validate_corpus(corpus, allow_offline_fixture=True)

    def test_duplicate_source_and_mixed_evaluation_receipts_are_rejected(self):
        source = fixture_source()
        with self.assertRaisesRegex(HumanSourceError, "repeats"):
            fixture_corpus([source, source])
        second = fixture_source(paper_id="second")
        second["family_receipt"]["evaluation_identity_sha256"] = "c" * 64
        second["source_sha256"] = value_sha256({k: v for k, v in second.items() if k != "source_sha256"})
        with self.assertRaisesRegex(HumanSourceError, "evaluation inventory"):
            fixture_corpus([source, second])

    def test_corpus_hash_and_json_roundtrip(self):
        corpus = fixture_corpus([fixture_source(fields={"weaknesses": "First", "strengths": "Second"})])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "corpus.json"
            path.write_text(json.dumps(corpus, sort_keys=True, ensure_ascii=False))
            loaded = load_corpus(path, allow_offline_fixture=True)
        self.assertEqual(loaded["sources"][0]["field_order"], ["value.weaknesses", "value.strengths"])
        self.assertEqual(loaded, corpus)
        corpus["sources"][0]["venue_year"] = "CHANGED"
        with self.assertRaises(HumanSourceError):
            validate_corpus(corpus, allow_offline_fixture=True)

    def test_formal_corpus_requires_actual_raw_bytes_locators_and_bound_family_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = root / "train.jsonl"
            record = {"id": "formal", "content": {"title": "Raw human paper"},
                      "reviews": [[["Reviewer", {"scores": {}, "value": {"review": "Raw exact text."}}]]]}
            raw.write_text(json.dumps(record) + "\n")
            evidence = root / "family.json"
            evidence.write_text(json.dumps({"status": "complete", "paper_id": "formal", "family_id": "family"}))
            bindings = [{"path": str(evidence), "sha256": file_sha256(evidence)}]
            family = {"protocol": "human-family-admission-v1", "status": "passed", "test_only": False,
                      "paper_id": "formal", "family_id": "family", "evaluation_identity_sha256": "b" * 64,
                      "unresolved": [], "conflicts": [], "evidence": bindings}
            source = source_from_record(record, provenance={"path": str(raw), "sha256": file_sha256(raw), "line": 1},
                                        thread=0, message=0, family_receipt=family)
            receipt = {"protocol": "human-corpus-admission-v1", "status": "passed", "test_only": False,
                       "evaluation_identity_sha256": "b" * 64, "unresolved": [], "conflicts": [], "evidence": bindings,
                       "source_ids_sha256": value_sha256([source["source_id"]])}
            corpus = make_corpus([source], admission_receipt=receipt)
            self.assertEqual(validate_corpus(corpus), corpus)
            raw.write_text(raw.read_text().replace("Raw exact text.", "Changed text."))
            with self.assertRaisesRegex(HumanSourceError, "raw train locator"):
                validate_corpus(corpus)

    def test_pending_admission_or_missing_evidence_is_never_formal(self):
        corpus = fixture_corpus([fixture_source()])
        corpus["status"] = "family_audit_pending"
        with self.assertRaisesRegex(HumanSourceError, "not admitted"):
            validate_corpus(corpus)
        source = fixture_source()
        source["family_receipt"].update(status="passed", test_only=False)
        with self.assertRaisesRegex(HumanSourceError, "family evidence"):
            validate_source(source)


if __name__ == "__main__":
    unittest.main()
