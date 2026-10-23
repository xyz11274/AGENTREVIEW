"""Read-only, non-model family screening for the frozen 40/125 sources.

Screening is evidence preparation, never an automatic admission decision.  It
binds all supplied evaluation partitions, source bytes and candidate relations.
The subsequent documented review must resolve each retained relation; missing
metadata and uncertain relationships remain quarantined.
"""
from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.data import canonical_title
from agentreview.research_v2.human_review_source import extract_fields
from agentreview.research_v2.io import atomic_write_json, file_sha256, read_json, value_sha256


def unwrap(value):
    while isinstance(value, dict) and set(value) == {"value"}:
        value = value["value"]
    return value


def project(record, *, raw_path, raw_sha256, line):
    content = {k: unwrap(v) for k, v in record.get("content", {}).items()}
    links = set()
    for key in ("pdf", "html", "code", "code_url", "arxiv", "arxiv_id", "_bibtex", "abstract"):
        value = content.get(key)
        if isinstance(value, str):
            links.update(re.findall(r"https?://[^\s<>\"{}]+", value))
    authors = content.get("authors", [])
    authorids = content.get("authorids", [])
    return {
        "paper_id": record["id"], "title": content.get("title"),
        "abstract": content.get("abstract"),
        "authors": authors if isinstance(authors, list) else [],
        "authorids": authorids if isinstance(authorids, list) else [],
        "paperhash": content.get("paperhash"), "venue_year": record.get("conference"),
        "official_pdf_locator": content.get("pdf"), "links": sorted(links),
        "raw_assets": {k: record.get(k) for k in ("MD_path", "PDF_path", "PDF_version_correct")},
        "raw_locator": {"path": str(raw_path.resolve()), "sha256": raw_sha256,
                        "line": line, "record_sha256": value_sha256(record)},
    }


def _author_set(row):
    return {canonical_title(v) for v in row["authors"] if isinstance(v, str) and canonical_title(v)}


def _title_words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").casefold()))


def prepare(*, samples, output_root, raw_train, raw_test):
    root = Path(output_root).resolve()
    if root.exists():
        raise ValueError("Use a new evidence directory; never overwrite an earlier review")
    samples = Path(samples).resolve()
    selected = read_json(samples)
    source_rows = [dict(row, cohort=cohort) for cohort, rows in selected["cohorts"].items() for row in rows]
    source_ids = {row["paper_id"] for row in source_rows}
    if len(source_rows) != 165 or len(source_ids) != 165:
        raise ValueError("Expected the frozen disjoint 40/125 lists")
    manifests, splits, scopes = {}, {"static": {}, "rotating": {}, "sealed_test": {}}, {}
    for family in ("paired", "pilot-0930"):
        for split in splits:
            path = REPO / "data" / family / split / "manifest.json"
            manifests[f"{family}/{split}"] = {"path": str(path), "sha256": file_sha256(path)}
            for row in read_json(path)["records"]:
                scopes.setdefault(row["paper_id"], []).append(f"{family}/{split}")
                splits[split].setdefault(row["paper_id"], row)
    original = REPO / "data/original/manifest.json"
    manifests["original/development"] = {"path": str(original), "sha256": file_sha256(original)}
    for split, key in (("static", "evolution_static"), ("rotating", "evolution_rotating_pool")):
        for pid in read_json(original)["splits"][key]["paper_ids"]:
            scopes.setdefault(pid, []).append("original/" + split)
            splits[split].setdefault(pid, {"paper_id": pid})
    original_final = REPO / "data/original/coco_1300/manifest.json"
    manifests["original/sealed_test"] = {"path": str(original_final), "sha256": file_sha256(original_final)}
    for row in read_json(original_final)["records"]:
        scopes.setdefault(row["paper_id"], []).append("original/sealed_test")
        splits["sealed_test"].setdefault(row["paper_id"], row)
    protected = set(scopes)
    if protected & source_ids:
        raise ValueError("A selected source is a direct evaluation identity")
    policy = {
        "protocol": "human-family-screening-policy-v1", "automatic_admission": False,
        "source_samples": {"path": str(samples), "sha256": file_sha256(samples)},
        "evaluation_manifests": manifests,
        "screening": {"title_sequence_ratio": .55, "title_word_jaccard": .35,
                      "abstract_tfidf_cosine": .25, "shared_named_authors": 2,
                      "nearest_abstracts_saved_per_source": 3,
                      "nearest_titles_saved_per_source": 3},
        "scope": "Compare165 selected sources with all supplied evaluation partitions; not all-pairs among40000 train papers.",
        "family_judgment": "Screening scores and absence of an edge are not proof; retained relations require documented adjudication. Missing abstracts/authors and unresolved version or research-family relations remain quarantined.",
        "summary": "Excluded from indexed human body; no AI rewrite or model call.",
    }
    atomic_write_json(root / "screening-policy.json", policy, reject_symlink=True)
    all_ids, raw_records, raw_bindings, scans = source_ids | protected, {}, {}, []
    selected_records = {}
    for raw_path in map(Path, (raw_train, raw_test)):
        digest, found, begun = hashlib.sha256(), {}, time.monotonic()
        with raw_path.open("rb") as stream:
            for line, raw in enumerate(stream, 1):
                digest.update(raw)
                record = json.loads(raw)
                if record.get("id") in all_ids:
                    found[record["id"]] = (record, line)
        sha = digest.hexdigest()
        raw_bindings[raw_path.name] = {"path": str(raw_path.resolve()), "sha256": sha}
        scans.append({"path": str(raw_path.resolve()), "sha256": sha,
                      "bytes": raw_path.stat().st_size, "rows": line,
                      "seconds": time.monotonic() - begun})
        for pid, (record, line) in found.items():
            projection = project(record, raw_path=raw_path, raw_sha256=sha, line=line)
            if pid in raw_records:
                old = raw_records[pid]
                if canonical_title(old["title"]) != canonical_title(projection["title"]):
                    raise ValueError("Raw train/test identity has differing titles")
                old.setdefault("additional_raw_locations", []).append(projection["raw_locator"])
            else:
                raw_records[pid] = projection
            if pid in source_ids and raw_path.name == "train.jsonl":
                selected_records[pid] = (record, line)
    if set(selected_records) != source_ids or protected - set(raw_records):
        raise ValueError("Missing selected source or evaluation raw identity")
    for row in source_rows:
        record, line = selected_records[row["paper_id"]]
        if line != row["line"] or value_sha256(record) != row["observed_features"]["record_sha256"]:
            raise ValueError("Frozen sampling source changed")
    for split, rows in splits.items():
        for pid, row in list(rows.items()):
            metadata = raw_records[pid]
            rows[pid] = {
                **row, "title": metadata["title"], "work_family": row.get("work_family") or "unresolved-export:" + pid,
                "version_ids": sorted(set(row.get("version_ids", [pid])) | {pid}),
                "all_evaluation_scopes": sorted(scopes[pid]), "raw_metadata": metadata,
            }
        atomic_write_json(root / "evaluation" / (split + ".json"), {
            "protocol": "human-protected-evaluation-v1", "records": [rows[k] for k in sorted(rows)],
            "input_manifests": manifests, "scope": "All current and historical supplied evaluation identities; no evaluation scores inspected",
        }, reject_symlink=True)
    from sklearn.feature_extraction.text import TfidfVectorizer
    evaluation = [raw_records[k] for k in sorted(protected)]
    sources = [raw_records[k] for k in sorted(source_ids)]
    tfidf = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), min_df=1, max_df=.95,
                           strip_accents="unicode", sublinear_tf=True)
    matrix = tfidf.fit_transform([str(row.get("title") or "") + " " + str(row.get("abstract") or "")
                                  for row in evaluation + sources])
    cosines = (matrix[len(evaluation):] @ matrix[:len(evaluation)].T).toarray()
    reviews, originals = [], []
    for i, source in enumerate(sources):
        source_words, author_set = _title_words(source["title"]), _author_set(source)
        pairs = []
        for j, target in enumerate(evaluation):
            target_words = _title_words(target["title"])
            title_ratio = SequenceMatcher(None, canonical_title(source["title"]), canonical_title(target["title"]), autojunk=False).ratio()
            jaccard = len(source_words & target_words) / max(1, len(source_words | target_words))
            shared_authors = sorted(author_set & _author_set(target))
            exact = [key for key in ("paperhash", "official_pdf_locator") if source.get(key) and source.get(key) == target.get(key)]
            links = sorted(set(source["links"]) & set(target["links"]))
            triggers = []
            if title_ratio >= .55: triggers.append("title_sequence")
            if jaccard >= .35: triggers.append("title_words")
            if float(cosines[i, j]) >= .25: triggers.append("abstract_similarity")
            if len(shared_authors) >= 2: triggers.append("shared_authors")
            if exact or links: triggers.append("shared_identity_or_resource")
            pairs.append({"evaluation_paper_id": target["paper_id"], "evaluation_title": target["title"],
                          "title_sequence_ratio": round(title_ratio, 6), "title_word_jaccard": round(jaccard, 6),
                          "abstract_tfidf_cosine": round(float(cosines[i, j]), 6),
                          "shared_named_authors": shared_authors, "exact_identity_fields": exact,
                          "shared_links": links, "triggers": triggers})
        nearest_ids = {p["evaluation_paper_id"] for p in sorted(pairs, key=lambda p: (-p["abstract_tfidf_cosine"], p["evaluation_paper_id"]))[:3]}
        nearest_ids.update(p["evaluation_paper_id"] for p in sorted(pairs, key=lambda p: (-p["title_sequence_ratio"], p["evaluation_paper_id"]))[:3])
        retained = [p for p in pairs if p["triggers"] or p["evaluation_paper_id"] in nearest_ids]
        retained.sort(key=lambda p: (-bool(p["triggers"]), -p["abstract_tfidf_cosine"], p["evaluation_paper_id"]))
        reviews.append({"source": source, "protected_evaluation_unique_ids": len(evaluation),
                        "screened_pairs": len(pairs), "retained_relations": retained,
                        "status": "awaiting_documented_review", "admitted": False})
        record, line = selected_records[source["paper_id"]]
        locators = []
        for ti, thread in enumerate(record.get("reviews", [])):
            for mi, message in enumerate(thread):
                if not (isinstance(message, list) and len(message) == 2 and message[0] == "Reviewer"
                        and isinstance(message[1], dict) and "scores" in message[1]): continue
                try: fields = extract_fields(message)
                except ValueError: continue
                locators.append({"thread": ti, "message": mi,
                                 "fields": {key: {"codepoints": len(text), "sha256": hashlib.sha256(text.encode()).hexdigest()}
                                            for key, text in fields.items()},
                                 "official_note_status": "official_note_not_verified_in_export"})
        originals.append({"paper_id": source["paper_id"], "raw_locator": source["raw_locator"], "reviews": locators})
    result = {
        "protocol": "human-family-screening-results-v1", "formal_corpus": False,
        "admitted": False, "status": "documented_family_review_pending", "test_only": False,
        "sources": reviews, "source_samples": policy["source_samples"], "raw_bindings": raw_bindings,
        "raw_scans": scans, "evaluation_unique_ids": len(protected),
        "evaluation_partition_counts": {k: len(v) for k, v in splits.items()},
        "evaluation_scope_counts": {scope: sum(scope in x for x in scopes.values()) for scope in sorted(manifests)
                                    if scope in {a for x in scopes.values() for a in x}},
        "model_calls": {"embedding": 0, "generative": 0, "coco": 0},
        "screening_policy_sha256": file_sha256(root / "screening-policy.json"),
    }
    atomic_write_json(root / "family-screening.json", result, reject_symlink=True)
    atomic_write_json(root / "source-originals-index.json", {
        "protocol": "human-real-original-locators-v1", "formal_corpus": False, "admitted": False,
        "sources": originals, "samples": policy["source_samples"], "raw_bindings": raw_bindings,
        "notice": "Exact original-source locators; this is not an admitted corpus.",
    }, reject_symlink=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, default=REPO / "docs/data-audits/human-hardening-20261023/provisional-v3/provisional-samples.json")
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--raw-train", type=Path, default=REPO.parent / "OpenReview/train.jsonl")
    parser.add_argument("--raw-test", type=Path, default=REPO.parent / "OpenReview/test.jsonl")
    value = prepare(**vars(parser.parse_args()))
    print(json.dumps({"sources": len(value["sources"]), "evaluation_unique_ids": value["evaluation_unique_ids"],
                      "partition_counts": value["evaluation_partition_counts"], "status": value["status"]}))


if __name__ == "__main__":
    main()
