"""Offline report gates; all scores and receipts below are explicit fixtures."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

from agentreview.operations import monitor
from agentreview.research_v2.paths import system_path


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return monitor.file_ref(path)


def hashed(value, field):
    return {**value, field: monitor.digest(value)}


class ReportGates(unittest.TestCase):
    def test_kind_mapping_requires_exactly_three_distinct_arms(self):
        final = {"recipes": {"arbitrary-n": {"kind": "no_memory"}, "arbitrary-f": {"kind": "seed"},
                             "arbitrary-e": {"kind": "champion"}},
                 "results": {"arbitrary-n": {}, "arbitrary-f": {}, "arbitrary-e": {}}}
        self.assertEqual(set(monitor.arms(final)), {"N", "F_matched", "E_matched"})
        final["recipes"]["arbitrary-e"]["kind"] = "seed"
        with self.assertRaisesRegex(ValueError, "exactly one"):
            monitor.arms(final)

    def test_partial_final_never_emits_scores_and_pid_reuse_is_detected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ticks = system_path("proc", str(os.getpid()), "stat").read_text().rsplit(")", 1)[1].split()[19]
            state = {"status": "running", "pid": os.getpid(), "process_start_ticks": ticks,
                     "stage": "development", "seed": 1000}
            write(root / "study-state.json", state)
            write(root / "runs/seed-0/final/final-test.json", {"status": "complete", "results": {"fake": {"static_score": 99}}})
            observed = monitor.sample(root)
            self.assertEqual(observed["status"], "running")
            self.assertIsNone(observed["results"])
            self.assertNotIn("99", monitor.markdown(observed))
            state["process_start_ticks"] = "wrong-start-identity"
            write(root / "study-state.json", state)
            self.assertEqual(monitor.sample(root)["status"], "failed")

    def fixture(self, root):
        generation = {"offline_fixture": True}
        ids = [f"fixture-paper-{number}" for number in range(20)]
        members, systems, finals = [], [], {}
        for seed in monitor.SEEDS:
            run = root / f"seed-{seed}"
            manifest = write(run / "metadata.json", {"records": [{"paper_id": pid} for pid in ids]})
            protocol = {"splits": {"sealed_test": manifest}, "evolution": {"random_seed": seed}}
            protocol_ref = write(run / "protocol.json", protocol)
            program_path = run / "fixture-program.py"
            program_path.write_text("# OFFLINE REPORT FIXTURE ONLY\n")
            program = monitor.file_ref(program_path)
            fixed = {"candidate_id": "fixture-fixed", "program": program, "program_sha256": program["sha256"]}
            evolved = {**fixed, "candidate_id": "fixture-child", "parent_id": "fixture-fixed"}
            definitions = [("arbitrary-n", "no_memory", fixed, 3.0), ("arbitrary-f", "seed", fixed, 4.0),
                           ("arbitrary-e", "champion", evolved, 4.25)]
            frozen_recipes = {key: {"candidate": candidate, "kind": kind} for key, kind, candidate, _ in definitions}
            winner = hashed({"status": "complete", "generation_identity": generation,
                "experiment_protocol_sha256": monitor.digest(protocol), "recipes": frozen_recipes,
                "winner": {"key": "arbitrary-e"}}, "freeze_id")
            winner_ref = write(run / "winner.json", winner)
            quota = write(run / "quotas.json", {"protocol": "human-final-quota-table-v1",
                "prepared_before_generation": True, "frozen_system": winner_ref,
                "experiment_protocol_sha256": monitor.digest(protocol),
                "summary": {"pair_count": 100, "identical_input_pairs": 100,
                            "effective_nonzero_nonidentical_pairs": 0}})
            final = {"status": "complete", "freeze_id": winner["freeze_id"], "recipes": {},
                     "results": {}, "human_matched_quotas": quota}
            for key, kind, candidate, score in definitions:
                identity = {"candidate": candidate, "experiment_protocol_sha256": monitor.digest(protocol)}
                rows = [{"paper_id": pid, "status": "complete", "partition": "sealed_test", "candidate_id": key,
                         "evaluation_epoch": 0, "run_id": f"fixture-{seed}", "scoring_protocol": {"fixture": True},
                         "metrics": {"Paper.": score}, "metric_counts": {"Paper.": 1}} for pid in ids]
                paper_refs = [write(run / key / f"row-{index}.json", row) for index, row in enumerate(rows)]
                receipt = hashed({"protocol": "research-v2-development-coco-receipt-v1", "status": "complete",
                    "partition": "sealed_test", "purpose": "final_test", "review_target": "final", "paper_ids": ids,
                    "expected_count": 20, "complete_count": 20, "candidate_id": key, "candidate_identity": identity,
                    "evaluation_epoch": 0, "run_id": f"fixture-{seed}", "scoring_protocol": {"fixture": True},
                    "rows": rows, "papers": paper_refs, "mean_score": score,
                    "aggregate": {"absolute_scores": {"Paper.": score}, "paper_counts": {"Paper.": 20}}}, "receipt_id")
                assessment = write(run / key / "assessment.json", receipt)
                final["recipes"][key] = {"kind": kind, "candidate": candidate, "paper_ids": ids,
                    "split": "sealed_test", "memory_enabled": kind != "no_memory"}
                final["results"][key] = {"status": "complete", "identity": identity, "evaluation_epoch": 0,
                                        "static_score": score, "assessment": assessment}
            finals[seed] = final
            members.append({"seed": seed, "protocol": protocol_ref})
            systems.append({"seed": seed, "protocol": protocol_ref, "frozen_system": winner_ref})
        write(root / "all-searches-frozen.json", {"protocol": "three-search-freeze-v1", "status": "all_frozen",
            "random_seeds": monitor.SEEDS, "generation_identity": generation, "systems": systems})
        return {"generation_identity": generation, "searches": members}, finals

    def test_complete_bound_cohort_reports_kind_mapped_effects(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            study, finals = self.fixture(root)
            results = monitor.full_results(root, study, finals)
            self.assertEqual([row["seed"] for row in results], [0, 1000, 2000])
            self.assertTrue(all(row["E_minus_F"] == .25 and row["E_minus_N"] == 1.25 for row in results))
            self.assertTrue(all(row["champion_program_matches_fixed_seed"] for row in results))
            self.assertFalse(any(row["champion_is_initial_seed"] for row in results))

    def test_missing_paper_metric_blocks_all_effect_scores(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            study, finals = self.fixture(root)
            result = finals[0]["results"]["arbitrary-e"]
            receipt = monitor.checked(result["assessment"])
            receipt["rows"][0]["metric_counts"]["Paper."] = 0
            receipt["papers"][0] = write(Path(receipt["papers"][0]["path"]), receipt["rows"][0])
            receipt = hashed({key: item for key, item in receipt.items() if key != "receipt_id"}, "receipt_id")
            result["assessment"] = write(Path(result["assessment"]["path"]), receipt)
            with self.assertRaisesRegex(ValueError, "Every final paper"):
                monitor.full_results(root, study, finals)


if __name__ == "__main__":
    unittest.main()
