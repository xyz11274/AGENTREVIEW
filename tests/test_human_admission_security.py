"""Negative admission cases use local fixture files, never real models."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from agentreview.research_v2 import human_review_source as source_module
from agentreview.research_v2.human_review_source import (
    HumanSourceError, VerifiedCorpus, source_from_record, validate_source,
    validate_corpus, load_verified_corpus, evaluation_identity_sha256,
)
from agentreview.research_v2.io import file_sha256, value_sha256
from human_source_test_support import formal_source_corpus, evaluation_fixture_paths


def rebind_evidence(source, mutate):
    binding = source["family_receipt"]["evidence"][0]
    path = Path(binding["path"])
    document = json.loads(path.read_text())
    mutate(document)
    path.write_text(json.dumps(document))
    binding["sha256"] = file_sha256(path)
    source["source_sha256"] = value_sha256({key: value for key, value in source.items() if key != "source_sha256"})


class AdmissionSecurityTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.record = {"id": "p", "content": {"title": "Independent human source"},
                       "forum": "forum-p", "conference": "ICLR 2020", "reviews": [[["Reviewer", {
                           "scores": {}, "summary_of_the_paper": "DO NOT INDEX",
                           "value": {"review": "Raw unchanged original."}}]]]}

    def formal(self):
        return formal_source_corpus(self.root, self.record, evaluation_fixture_paths(self.root))

    def test_arbitrary_bound_json_is_not_family_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            evidence = root / "assertion.json"
            evidence.write_text(json.dumps({"status": "complete"}))
            record = {"id": "p", "content": {"title": "A source"}, "reviews": [[["Reviewer", {
                "scores": {}, "value": {"review": "Human source"}}]]]}
            family = {"protocol": "human-family-admission-v1", "status": "passed", "test_only": False,
                      "paper_id": "p", "family_id": "family-p", "evaluation_identity_sha256": "b" * 64,
                      "unresolved": [], "conflicts": [],
                      "evidence": [{"path": str(evidence), "sha256": file_sha256(evidence)}]}
            with self.assertRaisesRegex(HumanSourceError, "structured family evidence"):
                source_from_record(record, provenance={"path": str(root / "train.jsonl"),
                                   "sha256": "a" * 64, "line": 1}, thread=0, message=0,
                                   family_receipt=family)

    def test_rehashed_source_family_assertion_does_not_replace_evidence_semantics(self):
        source, _, _ = self.formal()
        rebind_evidence(source, lambda doc: doc["source_identity"].update(work_family="different"))
        with self.assertRaisesRegex(HumanSourceError, "exact raw source identity"):
            validate_source(source)

    def test_all_three_evaluation_partitions_are_required(self):
        source, _, _ = self.formal()
        rebind_evidence(source, lambda doc: doc["protected_evaluation"].pop("sealed_test"))
        with self.assertRaisesRegex(HumanSourceError, "all three actual"):
            validate_source(source)

    def test_explicit_test_supporting_evidence_is_rejected_formally(self):
        source, _, _ = self.formal()
        def mutate(evidence):
            reference = evidence["family_resolution"]["evidence"][0]
            path = Path(reference["path"])
            support = json.loads(path.read_text())
            support["test_only"] = True
            path.write_text(json.dumps(support))
            reference["sha256"] = file_sha256(path)
        rebind_evidence(source, mutate)
        with self.assertRaisesRegex(HumanSourceError, "Test-only family evidence"):
            validate_source(source)

    def test_rehashed_known_title_conflict_is_rejected_in_each_partition(self):
        for split in ("static", "rotating", "sealed_test"):
            with self.subTest(split=split):
                source, _, _ = self.formal()
                binding = source["family_receipt"]["evidence"][0]
                evidence = json.loads(Path(binding["path"]).read_text())
                manifest = Path(evidence["protected_evaluation"][split]["path"])
                body = json.loads(manifest.read_text())
                body["records"][0]["title"] = "INDEPENDENT HUMAN SOURCE"
                manifest.write_text(json.dumps(body))
                evidence["protected_evaluation"][split]["sha256"] = file_sha256(manifest)
                rows = {key: json.loads(Path(ref["path"]).read_text())["records"]
                        for key, ref in evidence["protected_evaluation"].items()}
                identity = evaluation_identity_sha256(rows)
                source["family_receipt"]["evaluation_identity_sha256"] = identity
                evidence["evaluation_identity_sha256"] = identity
                rebind_evidence(source, lambda doc: (doc.clear(), doc.update(evidence)))
                with self.assertRaisesRegex(HumanSourceError, "known family/version/title/asset conflict"):
                    validate_source(source)

    def test_renamed_train_file_is_not_a_trusted_raw_source(self):
        _, corpus, raw = self.formal()
        with patch.object(source_module, "TRUSTED_RAW_TRAIN_PATH", self.root / "canonical" / "train.jsonl"):
            with self.assertRaisesRegex(HumanSourceError, "host trusted raw train"):
                validate_corpus(corpus)

    def test_formal_raw_source_requires_host_configuration(self):
        _, corpus, _ = self.formal()
        with patch.object(source_module, "TRUSTED_RAW_TRAIN_PATH", None), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(HumanSourceError, "AGENTREVIEW_RAW_TRAIN"):
                validate_corpus(corpus)

    def test_host_environment_selects_explicit_trusted_raw_source(self):
        _, corpus, raw = self.formal()
        with patch.object(source_module, "TRUSTED_RAW_TRAIN_PATH", None), patch.dict(
                os.environ, {"AGENTREVIEW_RAW_TRAIN": str(raw)}):
            self.assertEqual(validate_corpus(corpus)["corpus_id"], corpus["corpus_id"])

    def test_exact_raw_forum_and_venue_metadata_are_verified(self):
        for key in ("forum_id", "venue_year"):
            source, corpus, raw = self.formal()
            source[key] = "fabricated"
            source["source_sha256"] = value_sha256({k: v for k, v in source.items() if k != "source_sha256"})
            corpus["sources"] = [source]
            corpus["corpus_id"] = value_sha256({k: v for k, v in corpus.items() if k != "corpus_id"})
            with patch.object(source_module, "TRUSTED_RAW_TRAIN_PATH", raw):
                with self.assertRaisesRegex(HumanSourceError, "forum/venue"):
                    validate_corpus(corpus)

    def test_official_note_identity_cannot_be_fabricated_by_rehashing(self):
        source, _, _ = self.formal()
        self.assertIsNone(source["note_identity"]["official_note_id"])
        source["note_identity"]["official_note_id"] = "invented-openreview-note"
        source["source_sha256"] = value_sha256({k: v for k, v in source.items() if k != "source_sha256"})
        with self.assertRaisesRegex(HumanSourceError, "explicitly local"):
            validate_source(source)

    def test_verified_object_is_immutable_and_reused_without_raw_rescan(self):
        _, corpus, raw = self.formal()
        path = self.root / "corpus.json"
        path.write_text(json.dumps(corpus))
        with patch.object(source_module, "TRUSTED_RAW_TRAIN_PATH", raw):
            with patch.object(source_module, "_verify_raw_sources", wraps=source_module._verify_raw_sources) as scan:
                verified = load_verified_corpus(path)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    copies = list(pool.map(lambda _: validate_corpus(verified), range(20)))
                self.assertEqual(scan.call_count, 1)
        self.assertTrue(all(item == corpus for item in copies))
        copies[0]["sources"][0]["fields"]["value.review"] = "caller mutation"
        self.assertEqual(verified["sources"][0]["fields"]["value.review"], "Raw unchanged original.")
        with self.assertRaises(TypeError):
            verified["sources"][0]["fields"]["value.review"] = "mutation"
        with self.assertRaises(TypeError):
            verified._canonical = "changed"
        with self.assertRaises(HumanSourceError):
            VerifiedCorpus(corpus)

    def test_fresh_load_revalidates_even_when_path_and_mtime_are_unchanged(self):
        import os
        _, corpus, raw = self.formal()
        path = self.root / "corpus.json"
        path.write_text(json.dumps(corpus))
        with patch.object(source_module, "TRUSTED_RAW_TRAIN_PATH", raw):
            verified = load_verified_corpus(path)
            old_stat = raw.stat()
            raw.write_text(raw.read_text().replace("Raw unchanged", "Raw CORRUPTED"))
            os.utime(raw, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
            self.assertEqual(validate_corpus(verified), corpus)
            with self.assertRaisesRegex(HumanSourceError, "raw train locator"):
                load_verified_corpus(path)


if __name__ == "__main__":
    unittest.main()
