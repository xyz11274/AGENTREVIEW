import fcntl
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from agentreview.research_v2.config import ResearchConfig
from agentreview.research_v2.data import prepare_data
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json
from agentreview.research_v2.memory import (
    build_memory_snapshot,
    retrieve_memory,
    seed_program_path,
    validate_memory_snapshot_artifact,
)
from agentreview.research_v2.meta import generate_final_review
from agentreview.research_v2.models import Paper
from agentreview.research_v2.review import run_specialist_review
from agentreview.research_v2.s2 import (
    FrozenS2Store,
    SemanticScholarSearchClient,
    build_frozen_s2_pool,
)


class FakeCompletion:
    def __init__(self, responses=None, error=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls = []

    def complete(self, messages, *, max_tokens, component, response_format=None):
        self.calls.append(
            {"messages": messages, "max_tokens": max_tokens, "component": component}
        )
        if self.error is not None:
            raise self.error
        if self.responses:
            return self.responses.pop(0)
        if component.startswith("specialist_review"):
            return "complete Specialist Review"
        if component == "memory_summarizer":
            return "fixed-hit summary"
        if component.startswith("internal_evaluator"):
            return json.dumps(
                {
                    "review_quality": 4,
                    "major_missing_points": ["missing ablation"],
                    "factual_evidence_issues": [],
                    "improvement_suggestions": ["request an ablation"],
                }
            )
        if component == "meta_synthesis":
            return json.dumps({
                "sections": [
                    {"role": role, "opinions": [
                        {"statement": f"The {role} review supports the paper's contribution.",
                         "source_roles": [role], "evidence_anchors": [],
                         "suggestions": ["Add a controlled ablation study."]}
                    ]}
                    for role in ("QUAL", "CLAR", "SIGN", "ORIG", "POL")
                ],
                "recommendation": "Accept",
            })
        raise AssertionError(component)


class CountingCompletion(FakeCompletion):
    def __init__(self, input_tokens, responses=None):
        super().__init__(responses=responses)
        self.input_tokens = input_tokens
        self.tokenize_calls = 0

    def count_chat_tokens(self, messages):
        self.tokenize_calls += 1
        return {"input_tokens": self.input_tokens, "max_model_len": 65536}


class ResearchV2Test(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paper_path = self.root / "paper.json"
        atomic_write_json(
            self.paper_path,
            Paper(
                paper_id="p1",
                title="Test Paper",
                abstract="An abstract about robust evaluation.",
                text="# Test Paper\n\nMethod and experiments.",
                source={"conference": "ICLR 2020"},
            ).to_dict(),
        )

    def tearDown(self):
        self.temp.cleanup()

    def _review_artifact(self, role="QUAL", review_id="r1", text="review"):
        return {
            "review_id": review_id,
            "paper_id": "p1",
            "role": role,
            "program_version": "secret-program-version",
            "review_text": text,
            "retrieval_provenance": {
                "memory": {
                    "context": "review experience",
                    "query": {"query_text": "Test Paper"},
                    "logs": [],
                    "seed_kind": "human-rule-field-paragraph-v1",
                },
                "s2": {"result_ids": [], "evidence": []},
            },
        }

    def _review_path(self, role="QUAL", review_id="r1", text="review"):
        path = self.root / f"{role}-{review_id}.json"
        atomic_write_json(path, self._review_artifact(role, review_id, text))
        return path

    def _evaluation_path(self, role="QUAL", review_id="r1", score=2.0):
        path = self.root / f"eval-{role}-{review_id}.json"
        atomic_write_json(
            path,
            {
                "evaluation_id": f"e-{review_id}",
                "review_id": review_id,
                "paper_id": "p1",
                "role": role,
                "review_quality": score,
                "major_missing_points": ["missing"],
                "factual_evidence_issues": ["unsupported"],
                "improvement_suggestions": ["improve"],
            },
        )
        return path

    def _empty_s2_pool(self) -> Path:
        path = self.root / "empty-s2.jsonl"
        if not path.is_file():
            path.write_text(
                json.dumps(
                    {
                        "paper_id": "p1",
                        "pool_version": "test-empty-s2-v1",
                        "retrieved_papers": [],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
        return path

    def test_immutable_json_rejects_changed_content(self):
        path = self.root / "artifact.json"
        atomic_write_json(path, {"value": 1})
        atomic_write_json(path, {"value": 1})
        with self.assertRaises(FileExistsError):
            atomic_write_json(path, {"value": 2})

    def test_formal_model_and_embedding_identities_are_pinned(self):
        with patch.dict(os.environ, {"AGENTREVIEW_RESPONSE_MODEL": "configured-response-model"}):
            config = ResearchConfig()
        self.assertEqual(config.model.temperature, 0.0)
        self.assertFalse(config.model.enable_thinking)
        self.assertEqual(config.model.model, "deepseek-v4.1-flash")
        self.assertEqual(config.model.response_model, "configured-response-model")
        self.assertEqual(config.model.api_key_env, "ARK_API_KEY")
        self.assertEqual(config.embedding_provider, "qwen3_embedding")
        self.assertEqual(len(config.embedding_revision), 40)



    def test_removed_ai_builds_reject_before_model_or_artifact_access(self):
        # Historical files remain traceable, without a current build adapter.
        client = FakeCompletion(error=AssertionError("retired build must not generate"))
        review_path = self._review_path(text="Historical AI output, not human corpus")
        before = review_path.read_bytes()
        for retired in ("vector_search", "llm_summarizer", "experience_learner"):
            with self.subTest(seed=retired):
                with self.assertRaisesRegex(ValueError, "removed"):
                    seed_program_path(retired)
                target = self.root / f"retired-{retired}.json"
                with self.assertRaisesRegex(ValueError, "AI memory build removed"):
                    build_memory_snapshot(role="QUAL", program_path=self.root / "missing.py",
                        program_version="retired", review_paths=[review_path],
                        evaluation_paths=[], output_path=target, seed_kind=retired,
                        completion_client=client, require_bubblewrap=False)
                self.assertFalse(target.exists())
        self.assertEqual(client.calls, [])
        self.assertEqual(review_path.read_bytes(), before)

    def test_old_snapshot_and_missing_source_mode_are_explicitly_rejected(self):
        legacy = self.root / "historical-snapshot.json"
        atomic_write_json(legacy, {"snapshot_protocol": "research-v2-memory-snapshot-v1",
                                  "snapshot": {"historical": "preserve"}})
        before = legacy.read_bytes()
        with self.assertRaisesRegex(ValueError, "old snapshots removed"):
            validate_memory_snapshot_artifact(read_json(legacy), path=legacy)
        for runtime in (None, {}, {"source_mode": "ai"}):
            with self.subTest(runtime=runtime):
                with self.assertRaisesRegex(ValueError, "explicit human runtime"):
                    retrieve_memory(paper=Paper.from_dict(read_json(self.paper_path)), role="QUAL",
                        program_path=seed_program_path("human-rule-field-paragraph-v1"),
                        snapshot_path=legacy, require_bubblewrap=False, memory_runtime=runtime)
        self.assertEqual(legacy.read_bytes(), before)

    def test_human_memory_is_role_local_deterministic_and_non_generative(self):
        from test_human_memory_adapter import build_fixture, retrieve
        _, _, embedding, snapshots = build_fixture(self.root,
            text="Quality:\nCheck ablations and statistical variance.")
        paper = Paper.from_dict(read_json(self.paper_path))
        first = retrieve(paper, embedding, snapshots["QUAL"])
        second = retrieve(paper, embedding, snapshots["QUAL"])
        self.assertEqual(first["query"], second["query"])
        self.assertEqual(first["context"], second["context"])
        self.assertIn("Check ablations and statistical variance.", first["context"])
        self.assertNotIn("# Test Paper", first["context"])
        empty = retrieve(paper, embedding, snapshots["CLAR"], role="CLAR")
        self.assertEqual(empty["context"], "")
        self.assertFalse(empty["memory_enabled"])
        self.assertEqual(empty["human_read"]["provenance"]["empty_reason"], "index_empty")

    def test_review_saves_raw_and_full_without_online_evaluation_or_writeback(self):
        from test_human_memory_adapter import build_fixture, runtime
        _, _, embedding, snapshots = build_fixture(self.root, enabled=False)
        snapshot = snapshots["QUAL"]
        program = seed_program_path("human-rule-field-paragraph-v1")
        before = file_sha256(snapshot)
        client = FakeCompletion()
        arguments = dict(paper_path=self.paper_path, role="QUAL", program_path=program,
            snapshot_path=snapshot, run_id="review-run", output_root=self.root,
            completion_client=client, model_identity={"model": "explicit-offline-reviewer", "offline_fixture": True},
            program_version="offline-human-seed", frozen_s2_path=self._empty_s2_pool(),
            embedding_client=embedding, embedding_identity={"compute_identity": embedding.human_compute_identity},
            require_bubblewrap=False, memory_enabled=False, memory_runtime=runtime(), max_tokens=4096)
        review = run_specialist_review(**arguments)
        review_dir = self.root / "reviews" / "review-run" / "p1"
        self.assertTrue((review_dir / "QUAL.raw.json").is_file())
        self.assertTrue((review_dir / "QUAL.json").is_file())
        self.assertEqual(review["review_text"], "complete Specialist Review")
        self.assertEqual(review["retrieval_provenance"]["s2"]["s2_disposition"], "consulted_no_use")
        self.assertEqual(file_sha256(snapshot), before)
        self.assertFalse((self.root / "evaluations").exists())
        self.assertEqual(len(client.calls), 1)
        with self.assertRaisesRegex(ValueError, "version differs"):
            run_specialist_review(**{**arguments, "run_id": "wrong-version", "program_version": "different-version"})
        self.assertEqual(len(client.calls), 1)

    def test_meta_has_no_score_and_never_falls_back_to_concat(self):
        paths = [
            self._review_path(role, f"r-{role}", f"{role} review")
            for role in ("QUAL", "CLAR", "SIGN", "ORIG", "POL")
        ]
        valid = generate_final_review(
            paper_path=self.paper_path,
            review_paths=paths,
            mode="meta",
            run_id="meta-run",
            output_root=self.root,
            completion_client=FakeCompletion(),
            model_identity={"model": "mock"},
        )
        self.assertNotIn("Final score", valid["review_text"])
        self.assertNotIn("Confidence:", valid["review_text"])
        invalid = FakeCompletion(
            [
                "Final score: 9\nFinal recommendation: Accept",
                "Confidence: 5\nFinal recommendation: Accept",
            ]
        )
        with self.assertRaisesRegex(RuntimeError, "requires a valid structured Final Review"):
            generate_final_review(
                paper_path=self.paper_path,
                review_paths=paths,
                mode="meta",
                run_id="meta-invalid",
                output_root=self.root,
                completion_client=invalid,
                model_identity={"model": "mock"},
            )
        self.assertFalse(
            (self.root / "final_reviews" / "meta-invalid" / "p1.json").exists()
        )

    def test_s2_self_match_is_rejected_at_runtime(self):
        pool = self.root / "s2.jsonl"
        pool.write_text(
            json.dumps(
                {
                    "paper_id": "p1",
                    "pool_version": "test",
                    "retrieved_papers": [
                        {"paperId": "s2-p1", "title": "Test Paper"}
                    ],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "self match"):
            FrozenS2Store(pool).retrieve(
                paper_id="p1", target_title="Test Paper", limit=5
            )

    def test_s2_builder_freezes_post_filter_order_without_generation(self):
        class Search:
            def search_title(self, title, *, limit):
                self.request = (title, limit)
                return [
                    {"paperId": "self", "title": "Test Paper"},
                    {"paperId": "a", "title": "Related A"},
                    {"paperId": "a", "title": "Related A duplicate id"},
                    {"paperId": "b", "title": "Related B"},
                ]

        path = self.root / "frozen-s2.jsonl"
        search = Search()
        manifest = build_frozen_s2_pool(
            targets=[{"paper_id": "p1", "canonical_query_title": "Test Paper"}],
            output_path=path,
            client=search,
            pool_version="test-pool",
            raw_limit=50,
            top_k=5,
        )
        record = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(search.request, ("Test Paper", 50))
        self.assertEqual(
            [value["paperId"] for value in record["retrieved_papers"]],
            ["a", "b"],
        )
        self.assertEqual(manifest["rejection_counts"]["exact_canonical_title"], 1)
        self.assertEqual(manifest["rejection_counts"]["duplicate_s2_id"], 1)
        self.assertEqual(len(record["raw_response_sha256"]), 64)

    def test_s2_builder_resumes_from_per_target_checkpoint(self):
        targets = [
            {"paper_id": "p1", "canonical_query_title": "First Paper"},
            {"paper_id": "p2", "canonical_query_title": "Second Paper"},
        ]
        path = self.root / "resumable-s2.jsonl"

        class InterruptedSearch:
            def __init__(self):
                self.calls = []

            def search_title(self, title, *, limit):
                self.calls.append((title, limit))
                if title == "Second Paper":
                    raise RuntimeError("transient interruption")
                return [{"paperId": "related-1", "title": "Related First"}]

        interrupted = InterruptedSearch()
        with self.assertRaisesRegex(RuntimeError, "transient interruption"):
            build_frozen_s2_pool(
                targets=targets,
                output_path=path,
                client=interrupted,
                pool_version="resumable-pool",
            )
        self.assertFalse(path.exists())
        self.assertEqual(
            len(list(path.with_name(f"{path.name}.parts").glob("*.json"))),
            1,
        )

        class ResumedSearch:
            def __init__(self):
                self.calls = []

            def search_title(self, title, *, limit):
                self.calls.append((title, limit))
                return [{"paperId": "related-2", "title": "Related Second"}]

        resumed = ResumedSearch()
        manifest = build_frozen_s2_pool(
            targets=targets,
            output_path=path,
            client=resumed,
            pool_version="resumable-pool",
        )
        self.assertEqual(resumed.calls, [("Second Paper", 50)])
        self.assertEqual(manifest["record_count"], 2)
        self.assertEqual(
            [json.loads(line)["paper_id"] for line in path.read_text().splitlines()],
            ["p1", "p2"],
        )

        class CompletedSearch:
            def search_title(self, title, *, limit):
                raise AssertionError("completed pool must not query the network")

        replay = build_frozen_s2_pool(
            targets=targets,
            output_path=path,
            client=CompletedSearch(),
            pool_version="resumable-pool",
        )
        self.assertEqual(replay["sha256"], manifest["sha256"])

    def test_s2_builder_rejects_a_second_process_for_the_artifact_root(self):
        path = self.root / "s2" / "locked.jsonl"
        path.parent.mkdir(parents=True)
        lock_path = path.parent / ".s2-build.lock"

        class Search:
            def search_title(self, title, *, limit):
                raise AssertionError("lock rejection must happen before HTTP")

        with lock_path.open("a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, "already running"):
                build_frozen_s2_pool(
                    targets=[
                        {"paper_id": "p1", "canonical_query_title": "Test Paper"}
                    ],
                    output_path=path,
                    client=Search(),
                    pool_version="locked-pool",
                )

    def test_s2_client_retries_transient_status_only(self):
        class FakeRequestException(Exception):
            pass

        class FakeResponse:
            def __init__(self, status_code, payload=None):
                self.status_code = status_code
                self.ok = status_code == 200
                self.headers = {}
                self.payload = payload or {"data": []}

            def raise_for_status(self):
                raise FakeRequestException(f"HTTP {self.status_code}")

            def json(self):
                return self.payload

        class FakeRequests:
            RequestException = FakeRequestException

            def __init__(self, responses):
                self.responses = list(responses)
                self.calls = 0

            def get(self, *args, **kwargs):
                self.calls += 1
                return self.responses.pop(0)

        client = SemanticScholarSearchClient(
            max_attempts=3,
            retry_base_seconds=0,
            min_request_interval_seconds=0,
        )
        unauthorized = FakeRequests([FakeResponse(401)])
        client.requests = unauthorized
        with self.assertRaisesRegex(FakeRequestException, "HTTP 401"):
            client.search_title("Paper", limit=5)
        self.assertEqual(unauthorized.calls, 1)

        transient = FakeRequests(
            [
                FakeResponse(429),
                FakeResponse(200, {"data": [{"paperId": "related"}]}),
            ]
        )
        client.requests = transient
        self.assertEqual(
            client.search_title("Paper", limit=5),
            [{"paperId": "related"}],
        )
        self.assertEqual(transient.calls, 2)

        retry_until_success = FakeRequests(
            [FakeResponse(429) for _ in range(8)]
            + [FakeResponse(200, {"data": [{"paperId": "eventual"}]})]
        )
        persistent_client = SemanticScholarSearchClient(
            max_attempts=None,
            retry_base_seconds=0,
            min_request_interval_seconds=0,
        )
        persistent_client.requests = retry_until_success
        self.assertEqual(
            persistent_client.search_title("Eventually Available", limit=5),
            [{"paperId": "eventual"}],
        )
        self.assertEqual(retry_until_success.calls, 9)

        empty = FakeRequests([FakeResponse(200, {"total": 0, "offset": 0})])
        client.requests = empty
        self.assertEqual(client.search_title("No Matching Paper", limit=5), [])
        self.assertEqual(empty.calls, 1)

        malformed = FakeRequests([FakeResponse(200, {"total": 1, "offset": 0})])
        client.requests = malformed
        with self.assertRaisesRegex(ValueError, "lacks data list"):
            client.search_title("Malformed Result", limit=5)

    def test_prepare_data_makes_three_disjoint_deterministic_splits(self):
        data_root = self.root / "dataset"
        asset_root = data_root / "assets"
        coco_root = data_root / "coco"
        (coco_root / "benchmark").mkdir(parents=True)
        (coco_root / "benchmark" / "benchmark_ICLR_2017.jsonl").write_text(
            json.dumps(
                {"id": "held-out", "content": {"title": "Held Out Title"}}
            )
            + "\n",
            encoding="utf-8",
        )
        records = []
        for index in range(7):
            paper_id = f"paper-{index}"
            relative = Path("train") / "MD" / paper_id
            folder = asset_root / relative
            folder.mkdir(parents=True)
            (folder / "md_content.md").write_text(
                f"# Paper {index}\n\nunique method {index}", encoding="utf-8"
            )
            records.append(
                {
                    "id": paper_id,
                    "MD_path": str(relative),
                    "conference": "ICLR 2020" if index % 2 == 0 else "ICLR 2021",
                    "content": {
                        "title": f"Paper {index}",
                        "abstract": f"Abstract {index}",
                        "paperhash": f"hash-{index}",
                    },
                }
            )
        held_folder = asset_root / "train" / "MD" / "held-copy"
        held_folder.mkdir(parents=True)
        (held_folder / "md_content.md").write_text(
            "# held", encoding="utf-8"
        )
        records.append(
            {
                "id": "held-copy",
                "MD_path": "train/MD/held-copy",
                "conference": "ICLR 2020",
                "content": {"title": "Held Out Title", "paperhash": "held-copy"},
            }
        )
        train = data_root / "train.jsonl"
        train.write_text(
            "".join(json.dumps(value) + "\n" for value in records),
            encoding="utf-8",
        )
        output = self.root / "prepared"
        manifest = prepare_data(
            train_clean_path=train,
            paper_asset_root=asset_root,
            coco_root=coco_root,
            output_root=output,
            split_sizes={
                "canonical_review_corpus": 1,
                "evolution_static": 1,
                "evolution_rotating_pool": 1,
            },
            seed=0,
        )
        ids = [
            paper_id
            for split in manifest["splits"].values()
            for paper_id in split["paper_ids"]
        ]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(manifest["rejection_counts"]["coco_canonical_title"], 1)
        self.assertEqual(len(list((output / "data" / "papers").glob("*.json"))), 3)





if __name__ == "__main__":
    unittest.main()
