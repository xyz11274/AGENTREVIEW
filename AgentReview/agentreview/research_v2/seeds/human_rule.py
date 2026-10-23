"""human-rule-field-paragraph-v1: deterministic spans over exact human fields.

Only KnowledgeBase.organize may evolve in the human experiment.  Reading and
materialization are host-owned; the legacy write/read methods are inert stubs.
"""
from dataclasses import dataclass
import re

INSTRUCTION_KNOWLEDGE_ITEM = "Keep human review fields unchanged; organize only exact source spans."
INSTRUCTION_QUERY = "Use the deterministic title and abstract query supplied by the host."
INSTRUCTION_RESPONSE = "Use historical human review experience as guidance, never current-paper evidence."
ALWAYS_ON_KNOWLEDGE = "Ground every judgment in the Frozen Paper."


@dataclass
class KnowledgeItem:
    source_id: str = ""
    reviewer_dimension: str = ""


@dataclass
class Query:
    query_text: str = ""
    reviewer_dimension: str = ""


def plan_review(toolkit, query, memory_context):
    evidence = toolkit.retrieve_current_s2(limit=5)
    selected_ids = []
    for item in evidence:
        result_id = str(
            item.get("paperId") or item.get("paper_id") or item.get("id") or ""
        )
        if result_id and result_id not in selected_ids:
            selected_ids.append(result_id)
    return {
        "protocol": "evolvable-review-plan-v1",
        "s2_disposition": "use" if selected_ids else "consulted_no_use",
        "selected_s2_ids": selected_ids,
        "decision_label": "seed_always_consult_top5",
        "usage_instruction": (
            "Use selected frozen S2 evidence only for related-work context; cite its "
            "IDs and do not treat it as evidence for claims about the current paper."
        ),
        "context_order": ["memory", "s2", "strategy"],
        "review_strategy": (
            "Review the Frozen Paper for the assigned specialist dimension. Apply "
            "Memory conditionally and keep current-paper claims grounded in the paper."
        ),
    }


class KnowledgeBase:
    def __init__(self, toolkit):
        self.toolkit = toolkit

    def write(self, item: KnowledgeItem, raw_text: str) -> None:
        # Human mode never invokes legacy writes or publishes this instance.
        return None

    def read(self, query: Query) -> str:
        # The host human-role-reader-v1 owns the frozen read implementation.
        return ""

    def organize(self, source):
        terms = {
            "QUAL": ["quality", "correctness", "methodology", "experiments", "reproducibility", "质量", "方法", "实验"],
            "CLAR": ["clarity", "presentation", "writing", "表达", "清晰度"],
            "SIGN": ["significance", "impact", "意义", "影响"],
            "ORIG": ["originality", "novelty", "原创性", "新颖性"],
            "POL": ["ethics", "ethical concerns", "data privacy", "plagiarism", "anonymity", "伦理", "隐私", "抄袭", "匿名性", "needs_ethics_review"],
        }
        result = []
        for field in source.field_order:
            text = source.fields[field]
            field_key = field.removeprefix("value.").removesuffix(".value").casefold()
            field_roles = [role for role, words in terms.items() if field_key in words]
            # Blank lines belong to the preceding paragraph, preserving bytes
            # and leading/trailing whitespace in half-open source coordinates.
            boundaries = [0]
            boundaries.extend(match.end() for match in re.finditer(r"\r?\n[ \t]*\r?\n(?:[ \t]*\r?\n)*", text))
            if boundaries[-1] != len(text):
                boundaries.append(len(text))
            cuts = []
            for start, end in zip(boundaries, boundaries[1:]):
                for offset in range(start, end, 1024):
                    cuts.append([offset, min(offset + 1024, end)])
            # Whitespace-only initial chunks must never disappear.  Merge into
            # the previous real chunk, or the following one if this is a prefix.
            merged = []
            leading = None
            for start, end in cuts:
                if not text[start:end].strip():
                    if merged:
                        merged[-1][1] = end
                    elif leading is None:
                        leading = start
                else:
                    merged.append([start if leading is None else leading, end])
                    leading = None
            for start, end in merged:
                roles = list(field_roles)
                for line in text[start:end].splitlines():
                    # Match full field keys or independent heading lines only;
                    # prose containing e.g. 'quality' never guesses a role.
                    heading = line.strip().strip("# ").removesuffix(":").strip().casefold()
                    for role, words in terms.items():
                        if heading in words and role not in roles:
                            roles.append(role)
                result.append({
                    "source_id": source.source_id, "field": field,
                    "start": start, "end": end,
                    "target_roles": roles or ["ALL"],
                    "group": "paragraph", "order": len(result),
                })
        return result
