"""Production admission gates using local raw fixtures, never model requests."""
import copy
import unittest

from agentreview.research_v2.experiment_protocol import (
    ExperimentProtocolError, load_experiment_protocol, pending_human_experiment_template,
)
from agentreview.research_v2.human_organization import SEED_PATH
from agentreview.research_v2.human_review_source import (
    evaluation_identity_sha256, make_corpus, source_from_record,
)
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


class HumanExperimentProtocolTest(unittest.TestCase):
    def setUp(self):
        # Reuse only fixture construction; no monkeypatch admits fixture corpora.
        from test_research_v2_experiment_protocol import ExperimentProtocolTest
        self.fixture = ExperimentProtocolTest()
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def human_config(self, evaluation_hash=None):
        f = self.fixture
        manifests = {split: read_json(path)["records"] for split, path in f.manifest_paths.items()}
        evaluation_hash = evaluation_hash or evaluation_identity_sha256(manifests)
        raw_record = {"id": "build-paper", "content": {"title": "build Study"},
                      "conference": "ICLR_2020", "reviews": [[["Reviewer", {
                          "scores": {}, "value": {"review": "Exact human text without any paper Markdown."}}]]]}
        raw = f.root / "train.jsonl"
        import json
        raw.write_text(json.dumps(raw_record) + "\n")
        evidence = atomic_write_json(f.root / "human-family-evidence.json", {
            "status": "complete", "evaluation_identity_sha256": evaluation_hash,
            "paper_id": "build-paper", "family_id": "family-build-paper"}, immutable=False)
        bindings = [f.ref(evidence)]
        family = {"protocol": "human-family-admission-v1", "status": "passed", "test_only": False,
                  "paper_id": "build-paper", "family_id": "family-build-paper", "evaluation_identity_sha256": evaluation_hash,
                  "unresolved": [], "conflicts": [], "evidence": bindings}
        source = source_from_record(raw_record, provenance={"path": str(raw), "sha256": file_sha256(raw), "line": 1},
                                    thread=0, message=0, family_receipt=family)
        admission = {"protocol": "human-corpus-admission-v1", "status": "passed", "test_only": False,
                     "evaluation_identity_sha256": evaluation_hash, "unresolved": [], "conflicts": [], "evidence": bindings,
                     "source_ids_sha256": value_sha256([source["source_id"]])}
        corpus = make_corpus([source], admission_receipt=admission)
        corpus_path = atomic_write_json(f.root / "human-corpus.json", corpus, immutable=False)
        human = pending_human_experiment_template()
        f.config["memory_source"] = human["memory_source"]
        f.config["memory_source"]["corpus"] = f.ref(corpus_path)
        f.config["initial_memory_programs"] = {"human-rule-field-paragraph-v1": f.ref(SEED_PATH)}
        f.config["generation"].update(memory_build_llm_calls=0, memory_read_llm_calls=0, memory_query_mode="deterministic")
        f.config["evolution"].update(mutable_scope="organize", organize_scope="single_review")
        f.config["human_comparison"] = human["human_comparison"]
        f.config["human_comparison"]["output_tokens"] = f.config["model"]["max_output_tokens"]
        f.config["embedding"]["human_compute_identity"] = {
            "model_id": "fixture", "model_revision": "fixed", "tokenizer_sha256": "a"*64,
            "input_format": "exact-utf8", "pooling": "last_token", "normalize": True,
            "dtype": "float32", "lane": "cpu", "runtime": {"fixture": "v1"},
            "attention": "eager", "batch_size": 1, "max_length": 2048,
            "input_contract": "complete-input-no-truncation-v2"}
        build = {**source["paper_identity"], "source_partition": "build", "assets": {}}
        atomic_write_json(f.manifest_paths["build"], {"protocol": "shared-memory-split-v1", "split": "build", "records": [build]}, immutable=False)
        f.rewrite_config()
        return corpus

    def test_formal_human_corpus_loads_without_paper_assets_and_keeps_eval_sealed(self):
        self.human_config()
        protocol = load_experiment_protocol(self.fixture.config_path)
        self.assertEqual(protocol.paper_paths("build", purpose="memory_build"), [])
        self.assertNotIn("content_sha256", protocol.records("build")[0])
        self.assertEqual(protocol.document["evolution"]["mutable_scope"], "organize")

    def test_positive_build_or_read_calls_and_instruction_query_are_rejected(self):
        self.human_config()
        f = self.fixture
        for key, value in (("memory_build_llm_calls", 1), ("memory_read_llm_calls", 1), ("memory_query_mode", "instruction")):
            original = f.config["generation"][key]
            f.config["generation"][key] = value
            f.rewrite_config()
            with self.subTest(key=key), self.assertRaisesRegex(ExperimentProtocolError, "zero build/read"):
                load_experiment_protocol(f.config_path)
            f.config["generation"][key] = original

    def test_family_receipt_must_bind_actual_evaluation_inventory(self):
        self.human_config(evaluation_hash="c"*64)
        with self.assertRaisesRegex(ExperimentProtocolError, "exact current evaluation"):
            load_experiment_protocol(self.fixture.config_path)

    def test_build_ids_and_family_metadata_must_match_corpus(self):
        self.human_config()
        for key, value in (("paper_id", "different-paper"), ("work_family", "different-family"), ("title", "Different title")):
            manifest = read_json(self.fixture.manifest_paths["build"])
            original = copy.deepcopy(manifest)
            manifest["records"][0][key] = value
            if key == "paper_id":
                manifest["records"][0]["version_ids"] = [value]
            atomic_write_json(self.fixture.manifest_paths["build"], manifest, immutable=False)
            self.fixture.rewrite_config()
            with self.subTest(key=key), self.assertRaises(ExperimentProtocolError):
                load_experiment_protocol(self.fixture.config_path)
            atomic_write_json(self.fixture.manifest_paths["build"], original, immutable=False)

    def test_organize_scope_reader_and_comparison_are_frozen(self):
        self.human_config()
        f = self.fixture
        mutations = [lambda c: c["evolution"].update(mutable_scope="memory"),
                     lambda c: c["evolution"].update(organize_scope="whole_corpus"),
                     lambda c: c["memory_source"]["reader_policy"].update(summary_enabled=True),
                     lambda c: c["memory_source"]["reader_policy"]["config"].update(top_k=20.0),
                     lambda c: c["human_comparison"].update(final_groups=["N", "F", "E", "extra"]),
                     lambda c: c["human_comparison"].update(output_tokens=1),
                     lambda c: c["human_comparison"].update(max_options=8192)]
        original = copy.deepcopy(f.config)
        for mutate in mutations:
            f.config = copy.deepcopy(original)
            mutate(f.config)
            f.rewrite_config()
            with self.assertRaises(ExperimentProtocolError):
                load_experiment_protocol(f.config_path)

    def test_compute_identity_requires_real_version_mapping_and_model_binding(self):
        self.human_config()
        f = self.fixture
        original = copy.deepcopy(f.config["embedding"]["human_compute_identity"])
        for key, value in (("runtime", "v1"), ("runtime", {}), ("runtime", {"fixture": float("nan")}),
                           ("model_revision", "other"), ("tokenizer_sha256", "unknown"), ("offline_fixture", True)):
            f.config["embedding"]["human_compute_identity"] = {**copy.deepcopy(original), key: value}
            f.rewrite_config()
            with self.subTest(key=key, value=value), self.assertRaises(ExperimentProtocolError):
                load_experiment_protocol(f.config_path)

    def test_pending_human_template_cannot_execute_and_does_not_change_legacy_template(self):
        template = pending_human_experiment_template()
        self.assertEqual(template["status"], "pending")
        self.assertEqual(template["generation"]["memory_build_llm_calls"], 0)
        self.assertEqual(template["human_comparison"]["final_groups"], ["N", "F_matched", "E_matched"])
        atomic_write_json(self.fixture.config_path, template, immutable=False)
        with self.assertRaisesRegex(ExperimentProtocolError, "status=frozen"):
            load_experiment_protocol(self.fixture.config_path)


if __name__ == "__main__":
    unittest.main()
