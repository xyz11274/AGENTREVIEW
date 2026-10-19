"""Dimension-scoped review memory: structured writes, fine-grained retrieval, bounded summaries."""

import re
from dataclasses import dataclass
from hashlib import sha256

INSTRUCTION_KNOWLEDGE_ITEM = (
    "Store compact, self-contained Review Experience entries. Keep the reviewer "
    "dimension, a subcategory tag, the polarity, the claim, and any explicit correction "
    "that separates an original erroneous claim from its fix. Never store a prior-paper "
    "fact as if it applied to the current paper."
)
INSTRUCTION_QUERY = (
    "The query carries the current paper's title/abstract and the reviewer dimension. "
    "Retrieve only dimension-consistent experience and treat it as reusable review "
    "practice, never as evidence about the current paper."
)
INSTRUCTION_RESPONSE = (
    "Return a short, dimension-keyed guidance block grouped by the dimension's own "
    "subcategories, with concrete review checks and author questions, preserved "
    "corrections, and source REVIEW EXPERIENCE ids. Stay within the stated character "
    "budget and assert no prior-paper fact about the current paper."
)
ALWAYS_ON_KNOWLEDGE = (
    "The summary is guidance, not evidence about the Frozen Paper; every current-paper "
    "claim and evidence anchor must be derived from the Frozen Paper itself."
)


@dataclass
class KnowledgeItem:
    topic: str = ""
    content: str = ""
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
    TOP_K = 48
    MAX_HITS = 6
    MAX_SUMMARY_CHARS = 4200
    MIN_SEGMENT_CHARS = 48
    MAX_SEGMENT_CHARS = 900

    SUBPATTERNS = (
        ("MET", ("theor", "proof", "lemma", "proposition", "theorem", "deriv", "formulat",
                 "guarantee", "assumption", "bound", "identifiab")),
        ("EXP", ("experiment", "dataset", "ablation", "benchmark", "baseline", "evaluat",
                 "hyperparam", "architect", "protocol", "empirical")),
        ("STA", ("significan", "confidence", "variance", "seed", "standard deviation",
                 "error bar", "statistical", "point estimate", "repeated run", "multi-run")),
        ("REP", ("reproduc", "code release", "released", "implementa", "data split",
                 "license", "supplement", "configur", "checkpoint")),
        ("CMP", ("compar", "prior work", "state of the art", "competit", "baseline",
                 "outperform")),
        ("WRT", ("organiz", "flow", "readab", "prose", "grammar", "typograph", "narrati",
                 "roadmap", "structure", "terminolog")),
        ("NOT", ("notat", "symbol", "defin", "index", "convent", "first use", "ambiguous")),
        ("FIG", ("figure", "caption", "table", "axis", "legend", "plot", "header", "row",
                 "column")),
        ("BRD", ("broader", "generality", "transfer", "domain", "applica", "reusab")),
        ("DOM", ("domain", "real-world", "regime", "benefit", "condition", "practitioner")),
        ("SOT", ("state of the art", "margin", "gain", "superior", "leading", "sota",
                 "beats")),
        ("IMP", ("impact", "ethic", "fair", "dual-use", "societal", "deploy", "risk",
                 "harm", "privacy", "environment")),
        ("PROB", ("problem", "task", "first to", "novel problem", "problem formulation")),
        ("MTH", ("method", "algorithm", "architect", "model", "design", "mechanism")),
        ("COM", ("combin", "compon", "integr", "pipeline", "building block")),
        ("ANL", ("insight", "analys", "propert", "behav", "diagnos", "characteriz",
                 "interpret")),
        ("NEG", ("negative result", "failure", "fail", "limitation", "underperform",
                 "worse", "degrad", "counterexample")),
        ("ANO", ("anonym", "double-blind", "identif", "leak", "author block")),
        ("DAT", ("data provenance", "dataset", "license", "pii", "consent", "terms of use")),
        ("ETH", ("ethic", "responsib", "misuse", "harm", "dual-use")),
        ("PLG", ("plagiar", "dual submission", "duplicat", "attribut", "prior art")),
    )

    MORPH = {
        "QUAL": ("MET", "EXP", "STA", "REP", "CMP"),
        "CLAR": ("WRT", "NOT", "FIG"),
        "SIGN": ("BRD", "DOM", "SOT", "IMP"),
        "ORIG": ("PROB", "MTH", "COM", "ANL", "EXP", "NEG"),
        "POL": ("ANO", "DAT", "ETH", "IMP", "PLG"),
    }

    FALLBACK = {
        "QUAL": (
            "check theory assumptions and necessity, experimental coverage and ablation "
            "isolation, statistical variance, reproducibility and release, and comparison "
            "breadth under matched settings"
        ),
        "CLAR": (
            "check organization and roadmap, notation defined at first use, and "
            "self-contained figures and tables"
        ),
        "SIGN": (
            "check broad relevance and transferability, domain benefit across settings, "
            "state-of-the-art standing with variance, and impact, fairness, and dual-use"
        ),
        "ORIG": (
            "check problem and method novelty beyond re-parameterization, combination "
            "rationale, analysis insight, new experimental resources, and negative results"
        ),
        "POL": (
            "check anonymity across text and references, data provenance and licensing, "
            "ethics and dual-use, impact and reproducibility checklists, and plagiarism or "
            "dual submission"
        ),
    }

    def __init__(self, toolkit):
        self.toolkit = toolkit
        self.collection = toolkit.create_vector_collection("review_experience_v4")
        self.seen = set()
        self.role_counts = {}

    @staticmethod
    def role_of(value):
        text = str(value or "").upper()
        for name in ("QUAL", "CLAR", "SIGN", "ORIG", "POL"):
            if name in text:
                return name
        return text

    def tags_of(self, text):
        low = str(text or "").lower()
        found = []
        for tag, keys in self.SUBPATTERNS:
            for key in keys:
                if key in low:
                    found.append(tag)
                    break
        return found

    def segments_of(self, raw_text):
        text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            return []
        joined = []
        for line in text.split("\n"):
            stripped = line.strip()
            if not stripped:
                joined.append("\n\n")
            elif stripped.startswith(("- ", "* ", "• ")) or re.match(r"^\d+[\.\)]\s", stripped) is not None:
                joined.append("\n\n" + stripped)
            else:
                joined.append(stripped + " ")
        blocks = [b.strip() for b in "".join(joined).split("\n\n") if b.strip()]
        segments = []
        for block in blocks:
            if len(block) <= self.MAX_SEGMENT_CHARS:
                segments.append(block)
                continue
            chunk = ""
            for sentence in re.split(r"(?<=[.;:!?])\s+", block):
                if chunk and len(chunk) + len(sentence) + 1 > self.MAX_SEGMENT_CHARS:
                    segments.append(chunk.strip())
                    chunk = sentence
                else:
                    chunk = (chunk + " " + sentence).strip()
            if chunk.strip():
                segments.append(chunk.strip())
        return [s for s in segments if len(s) >= self.MIN_SEGMENT_CHARS]

    def write(self, item: KnowledgeItem, raw_text: str) -> None:
        role = self.role_of(item.reviewer_dimension)
        topic = str(item.topic or "").strip()
        source = str(raw_text or item.content or "").strip()
        if not role or not source:
            return
        segments = self.segments_of(source)
        if not segments:
            segments = [source[: self.MAX_SEGMENT_CHARS]]
        entries = []
        ids = []
        metas = []
        for segment in segments:
            body = segment.strip()
            if not body:
                continue
            tags = self.tags_of(body)
            tag = tags[0] if tags else "GEN"
            entry = "[REVIEW EXPERIENCE role={} subcategory={} topic={}]\n{}".format(
                role, tag, topic, body
            )
            item_id = sha256(entry.encode("utf-8")).hexdigest()
            if item_id in self.seen:
                continue
            self.seen.add(item_id)
            entries.append(entry)
            ids.append(item_id)
            metas.append({
                "role": role,
                "subcategory": tag,
                "topic": topic,
                "tags": ",".join(tags[:6]),
                "chars": len(entry),
            })
        if not entries:
            return
        self.collection.add(entries, self.toolkit.embed(entries), metas, ids)
        self.role_counts[role] = int(self.role_counts.get(role, 0)) + len(entries)
        self.toolkit.log("write_segments", {
            "role": role,
            "topic": topic,
            "stored": len(entries),
            "role_total": self.role_counts.get(role, 0),
        })

    def fallback(self, role):
        checks = self.FALLBACK.get(role, "check general rigor and grounding in the current paper")
        return (
            "[NO IN-DOMAIN REVIEW EXPERIENCE RETRIEVED]\n"
            "No stored {} review was relevant to this paper. Apply these dimension checks "
            "directly to the Frozen Paper and ground every claim in the paper itself: {}."
        ).format(role, checks)

    def read(self, query: Query) -> str:
        text = str(query.query_text or "").strip()
        if not text:
            return ""
        role = self.role_of(query.reviewer_dimension)
        wants = list(self.MORPH.get(role, ()))
        focus = ", ".join(wants) if wants else "general rigor"
        probe = "{} reviewer dimension for the current paper. {} Focus subcategories: {}.".format(
            role, text, focus
        )
        probe_vectors = self.toolkit.embed([probe])
        if not probe_vectors:
            return ""
        results = self.collection.query(probe_vectors[0], top_k=self.TOP_K)
        candidates = []
        seen_keys = set()
        for result in results:
            meta = result.get("metadata") or {}
            hit_role = self.role_of(meta.get("role"))
            if role and hit_role and hit_role != role:
                continue
            body = str(result.get("text") or "").strip()
            if not body:
                continue
            key = body[:200]
            if key in seen_keys:
                continue
            seen_keys.add(key)
            tag = str(meta.get("subcategory") or "")
            preferred = 1 if (not wants or tag in wants) else 0
            score = float(result.get("score") or 0.0)
            candidates.append((preferred, score, str(result.get("id") or ""), tag, body))
        candidates.sort(key=lambda row: (-row[0], -row[1]))
        chosen = candidates[: self.MAX_HITS]
        self.toolkit.log("retrieval_hits", [
            {"id": row[2], "score": round(row[1], 4), "subcategory": row[3], "role": role}
            for row in chosen
        ])
        if not chosen:
            summary = self.fallback(role)
            self.toolkit.log("summarizer_output", summary)
            return summary
        entries = [
            "[{} | {}]\n{}".format(row[3] or "GEN", row[2][:12], row[4][: self.MAX_SEGMENT_CHARS])
            for row in chosen
        ]
        entries = self.toolkit.select_memory_entries(entries, purpose="summary_input")
        if not entries:
            summary = self.fallback(role)
            self.toolkit.log("summarizer_output", summary)
            return summary
        history = "\n\n".join(entries)
        prompt = (
            "Convert the retrieved Review Experience below into reusable peer-review "
            "guidance for the {} dimension. The hits may come from papers on unrelated "
            "topics; extract only transferable review practice and never assert a "
            "prior-paper fact about the current paper.\n"
            "Rules:\n"
            "- Group guidance under these subcategories when present: {}.\n"
            "- Give 1-3 concrete review checks or author questions per subcategory.\n"
            "- Preserve every explicit correction, stating the original erroneous claim "
            "and the correction separately.\n"
            "- Cite the originating REVIEW EXPERIENCE ids in square brackets.\n"
            "- Keep the entire answer under {} characters.\n\n"
            "Current paper query:\n{}\n\n"
            "Retrieved Review Experience:\n{}"
        ).format(role, focus, self.MAX_SUMMARY_CHARS, text, history)
        summary = str(self.toolkit.llm_completion(
            [{"role": "user", "content": prompt}],
            agent_name="Review Memory Summarizer",
        ))
        self.toolkit.log("summarizer_output", summary)
        return summary