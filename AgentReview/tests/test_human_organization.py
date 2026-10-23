import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentreview.research_v2.constants import ROLES
from agentreview.research_v2.human_organization import (
    HumanOrganizationError, SEED_PATH, coverage_report, interval_union,
    organize_source, require_nonempty_memory, validate_organize_only_candidate, validate_spans,
)
from agentreview.research_v2.human_review_source import source_from_record
from agentreview.research_v2.seeds.human_rule import KnowledgeBase


def source_for(fields):
    record = {"id": "p", "content": {"title": "Human paper"}, "reviews": [[["Reviewer", {"scores": {}, "value": fields}]]]}
    receipt = {"protocol": "human-family-admission-v1", "status": "offline_fixture", "test_only": True,
               "paper_id": "p", "family_id": "family", "evaluation_identity_sha256": "b" * 64,
               "unresolved": [], "conflicts": []}
    return source_from_record(record, provenance={"path": "/fixture/train.jsonl", "sha256": "a" * 64, "line": 1},
                              thread=0, message=0, family_receipt=receipt, allow_offline_fixture=True)


def span_for(source, start, end, roles=None, **extra):
    return {"source_id": source["source_id"], "field": "value.review", "start": start, "end": end,
            "target_roles": roles or ["QUAL"], "group": "paragraph", "order": 0, **extra}


class HumanOrganizationTest(unittest.TestCase):
    def validate(self, source, spans):
        return validate_spans(source, spans, allow_offline_fixture=True)

    def test_fixed_seed_exact_unicode_whitespace_and_full_coverage(self):
        text = "\r\n  评审 e\u0301 🧪.\r\n\r\nNext paragraph.  \n"
        source = source_for({"review": text, "strengths": "  Strengths unchanged.  "})
        plan = KnowledgeBase(None).organize(SimpleNamespace(**source))
        items = self.validate(source, plan)
        report = require_nonempty_memory([source], items, fixed_baseline=True)
        self.assertEqual(report["character_coverage"], 1)
        self.assertEqual(report["cross_role_copy_factor"], 5)
        self.assertTrue(all(item["target_roles"] == list(ROLES) for item in items))
        rendered = "".join(item["text"] for item in items if item["field"] == "value.review")
        self.assertEqual(rendered, text)

    def test_long_whitespace_chunks_are_merged_without_losing_coverage(self):
        for text in ("A" + " " * 4000 + "B", " " * 3000 + "B", "A" + " " * 3000,
                     " " * 2500 + "\n\n" + "B" + "\n\n" + " " * 2500):
            with self.subTest(length=len(text)):
                source = source_for({"review": text})
                items = self.validate(source, KnowledgeBase(None).organize(SimpleNamespace(**source)))
                self.assertEqual("".join(item["text"] for item in items), text)
                self.assertTrue(all(item["text"].strip() for item in items))
                self.assertEqual(require_nonempty_memory([source], items, fixed_baseline=True)["character_coverage"], 1)

    def test_roles_use_complete_heading_or_field_key_not_arbitrary_prose(self):
        source = source_for({"review": "Quality\nCheck the reported result.\n\nThe quality is discussed in prose.",
                             "needs_ethics_review": "No concerns stated."})
        items = self.validate(source, KnowledgeBase(None).organize(SimpleNamespace(**source)))
        self.assertEqual(items[0]["target_roles"], ["QUAL"])
        self.assertEqual(items[1]["target_roles"], list(ROLES))
        self.assertEqual(items[2]["target_roles"], ["POL"])

    def test_span_cannot_inject_text_cross_source_or_forge_coordinates(self):
        source = source_for({"review": "Original exact text"})
        for changes in ({"text": "Paraphrase"}, {"source_id": "other"}, {"field": "summary_of_the_paper"},
                        {"start": True}, {"start": -1}, {"end": 1000}, {"start": 2, "end": 2},
                        {"target_roles": ["META"]}, {"target_roles": []}, {"group": "free prose as metadata"}):
            span = span_for(source, 0, 4)
            span.update(changes)
            with self.subTest(changes=changes), self.assertRaises(HumanOrganizationError):
                self.validate(source, [span])

    def test_exact_duplicate_role_routes_deduplicate_and_all_expands(self):
        source = source_for({"review": "abcdefghij"})
        items = self.validate(source, [span_for(source, 0, 5), span_for(source, 0, 5),
                                      span_for(source, 0, 5, ["ALL"])])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["target_roles"], list(ROLES))
        self.assertEqual(coverage_report([source], items)["character_coverage"], .5)
        self.assertEqual(coverage_report([source], items)["exact_duplicate_role_routes_removed"], 2)

    def test_coverage_uses_interval_union_and_shared_denominator(self):
        source = source_for({"review": "abcdefghij"})
        items = self.validate(source, [span_for(source, 0, 6, ["QUAL", "CLAR"]), span_for(source, 3, 8, ["QUAL"])])
        report = coverage_report([source], items)
        self.assertEqual(report["indexed_characters"], 8)
        self.assertEqual(report["character_coverage"], .8)
        self.assertEqual(report["per_role"]["CLAR"]["character_coverage"], .6)
        self.assertTrue(report["per_role"]["POL"]["empty"])
        self.assertEqual(report["uncovered"][0]["start"], 8)
        self.assertEqual(interval_union([[3, 6], [0, 4], [6, 8]]), [[0, 8]])

    def test_empty_role_is_reported_but_all_empty_candidate_is_rejected(self):
        source = source_for({"review": "abcdefghij"})
        partial = self.validate(source, [span_for(source, 0, 2)])
        self.assertTrue(require_nonempty_memory([source], partial)["per_role"]["POL"]["empty"])
        with self.assertRaisesRegex(HumanOrganizationError, "all-empty"):
            require_nonempty_memory([source], [])
        with self.assertRaisesRegex(HumanOrganizationError, "every admitted"):
            require_nonempty_memory([source], partial, fixed_baseline=True)

    def test_only_organize_body_may_change_and_candidate_is_not_executed(self):
        original = SEED_PATH.read_text()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "program.py"
            path.write_text(original)
            validate_organize_only_candidate(path)
            path.write_text(original.replace('"group": "paragraph"', '"group": "segment"'))
            validate_organize_only_candidate(path)
            for code in (original.replace('ALWAYS_ON_KNOWLEDGE = ', 'ALWAYS_ON_KNOWLEDGE = "Changed" + '),
                         original.replace('class Query:', 'class Query:\n    extra: str = ""'),
                         original.replace('self.toolkit = toolkit', 'self.toolkit = None'),
                         original + '\nopen("SENTINEL", "w").write("bad")\n',
                         original.replace('        terms = {', '        import os\n        terms = {')):
                path.write_text(code)
                with self.subTest(code=code[-80:]), self.assertRaises(HumanOrganizationError):
                    validate_organize_only_candidate(path)
            self.assertFalse((Path(temporary) / "SENTINEL").exists())

    def test_real_isolated_seed_replays_exact_plan_without_build_model_tools(self):
        source = source_for({"review": "Quality\nExact original.\n\nOther text."})
        original = source["fields"].copy()
        items = organize_source(source, require_bubblewrap=True, allow_offline_fixture=True)
        self.assertEqual(source["fields"], original)
        self.assertEqual(require_nonempty_memory([source], items, fixed_baseline=True)["character_coverage"], 1)
        # Even the isolated input projection is read-only; failure is explicit.
        code = SEED_PATH.read_text().replace('        terms = {',
            '        source.fields["value.review"] = "Changed child text"\n        terms = {')
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "program.py"
            path.write_text(code)
            from agentreview.reviewer_runtime.sandbox import SandboxError
            with self.assertRaisesRegex(SandboxError, "mappingproxy"):
                organize_source(source, path, require_bubblewrap=True, allow_offline_fixture=True)
        self.assertEqual(source["fields"], original)

    def test_organizer_model_capability_is_denied_in_child_and_host(self):
        from agentreview.reviewer_runtime.sandbox import SandboxError
        source = source_for({"review": "Exact original."})
        code = SEED_PATH.read_text().replace('        terms = {',
            '        self.toolkit.llm_completion([{"role": "user", "content": "rewrite"}])\n        terms = {')
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "program.py"
            path.write_text(code)
            with self.assertRaisesRegex(HumanOrganizationError, "pure-rule|nonlocal"):
                organize_source(source, path, require_bubblewrap=True, allow_offline_fixture=True)


if __name__ == "__main__":
    unittest.main()
