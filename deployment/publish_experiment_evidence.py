"""Build or verify the GitHub evidence manifest without modifying run artifacts.

Run from any directory with Python 3. The manifest records the complete smallflow
inventory, including the hashes and reasons for files deliberately left local.
Other historical runs contribute reports and top-level JSON summaries only.
This command never stages, commits, pushes, or launches an experiment.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "artifacts/smallflow-0930-20261009-v2"
OUT = ROOT / "docs/experiment-sharing/evidence"
MANIFEST = OUT / "publication-manifest.jsonl"
TEXT = {".json", ".jsonl", ".md", ".csv", ".txt", ".py", ".diff", ".sh"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def local_path(value: str) -> Path:
    """Resolve original receipt paths in a checkout at a different location."""
    prefix = "/data/xyj/shengao/AgentReview_0930/"
    if value.startswith(prefix):
        return ROOT / value[len(prefix):]
    path = Path(value)
    if path.is_absolute():
        raise ValueError(f"External receipt path: {value}")
    return ROOT / path


def exclusion(path: Path) -> str | None:
    if path.is_symlink():
        return "symlink"
    if "__pycache__" in path.parts:
        return "python_cache"
    if path.name.endswith(".stream.jsonl"):
        return "raw_sse_chunks"
    if path.name.endswith(".progress.json"):
        return "transient_request_progress"
    if path.name == "worker-events.jsonl":
        return "verbose_worker_events"
    if path.suffix not in TEXT and path.name not in {"LICENSE", "NOTICE"}:
        return "binary_cache_lock_or_log"
    if path.stat().st_size >= 100_000_000:
        return "large_file"
    # Fail closed instead of silently publishing an unrecognized binary file.
    path.read_text(encoding="utf-8")
    return None


def scoped_files():
    for path in sorted(RUN.rglob("*")):
        if path.is_file():
            yield path, "smallflow_core"
    for run in sorted((ROOT / "artifacts").iterdir()):
        if not run.is_dir() or run == RUN:
            continue
        paths = {p for p in run.glob("*.json") if p.is_file()}
        for phase in ("search", "final"):
            paths.update(p for p in (run / phase).glob("*.json") if p.is_file())
        report = run / "report"
        paths.update(p for p in report.rglob("*") if p.is_file())
        for path in sorted(paths):
            yield path, "historical_summary_only"


def derive_results() -> dict:
    """Recompute every displayed mean from complete per-paper assessments."""
    rows = []
    groups = []
    for phase in ("search", "final", "round-test"):
        assessments = [(p.parts[-4], p) for p in
                       (RUN / phase / "assessments").glob("e*/*/r*/coco/assessment.json")]
        if phase == "round-test":
            state = json.loads((RUN / phase / "final-rounds.json").read_text())
            reference = state["results"]["candidate-0002"]["assessment"]
            reused = local_path(reference["path"])
            assert sha256(reused) == reference["sha256"]
            assessments.append(("candidate-0002", reused))
        for comparison, path in sorted(assessments):
            receipt = json.loads(path.read_text())
            assert receipt["status"] == "complete", path
            assert receipt["complete_count"] == receipt["expected_count"] == 3, path
            assert receipt["evaluation_epoch"] == 0, path
            entries = receipt["rows"]
            assert len(entries) == 3 and len({r["paper_id"] for r in entries}) == 3, path
            scores = []
            for row in entries:
                assert row["status"] == "complete" and row["evaluation_epoch"] == 0, path
                score = float(row["metrics"]["Paper."])
                scores.append(score)
                rows.append({
                    "phase": phase,
                    "comparison": comparison,
                    "paper_id": row["paper_id"],
                    "evaluation_epoch": row["evaluation_epoch"],
                    "Paper.": score,
                    "assessment": str(path.relative_to(ROOT)),
                    "assessment_sha256": sha256(path),
                })
            assert abs(mean(scores) - receipt["mean_score"]) < 1e-9, path
            groups.append({"phase": phase, "comparison": comparison,
                           "papers": len(scores), "Paper.": mean(scores)})
    counts = Counter(g["phase"] for g in groups)
    assert counts == {"search": 13, "final": 8, "round-test": 3}, counts
    # Round-test candidate-0002 reuses the final Champion's same held-out scores.
    def scores_for(phase, key):
        return {r["paper_id"]: r["Paper."] for r in rows
                if r["phase"] == phase and r["comparison"] == key}
    assert scores_for("final", "champion") == scores_for("round-test", "candidate-0002")
    with (OUT / "per-paper-scores.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    result = {"run": str(RUN.relative_to(ROOT)), "metric": "Paper.",
              "group_counts": dict(counts), "groups": groups,
              "note": "round-test candidate-0002 reuses final champion; rows are not independent samples"}
    (OUT / "recomputed-results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def build() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    totals = Counter()
    reasons = Counter()
    scopes = Counter()
    with MANIFEST.open("w", encoding="utf-8") as stream:
        for path, scope in scoped_files():
            reason = exclusion(path)
            published = reason is None
            size = path.stat().st_size
            record = {"path": str(path.relative_to(ROOT)), "bytes": size,
                      "sha256": sha256(path), "published": published,
                      "scope": scope, "exclusion": reason}
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            totals["inventoried_files"] += 1
            totals["inventoried_bytes"] += size
            totals["published_files" if published else "excluded_files"] += 1
            totals["published_bytes" if published else "excluded_bytes"] += size
            if published:
                scopes[scope] += 1
            else:
                reasons[reason] += 1
    freeze = json.loads((RUN / "code-freeze.json").read_text())
    frozen_files = []
    for record in freeze["files"]:
        path = local_path(record["copy"]["path"])
        assert sha256(path) == record["copy"]["sha256"], path
        frozen_files.append(path)
    baseline = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    summary = {"source_git_head_when_prepared": baseline,
               "primary_run": str(RUN.relative_to(ROOT)), "totals": dict(totals),
               "published_scope_counts": dict(scopes), "exclusions": dict(reasons),
               "local_frozen_files_verified": len(frozen_files),
               "frozen_files_published": sum(exclusion(p) is None for p in frozen_files),
               "manifest_sha256": sha256(MANIFEST),
               "scope_note": "Primary run core text; other runs reports and root JSON only. Not a full replay bundle. Original bytes and absolute receipt paths retained."}
    derive_results()
    (OUT / "publication-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def verify(stage_list: Path | None, tracked: bool) -> None:
    summary = json.loads((OUT / "publication-summary.json").read_text())
    assert sha256(MANIFEST) == summary["manifest_sha256"], "Manifest hash mismatch"
    indexed = {}
    if tracked:
        index_output = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=ROOT)
        for entry in index_output.decode().split("\0"):
            if entry:
                metadata, name = entry.split("\t", 1)
                mode, oid, stage = metadata.split()
                assert stage == "0", f"Unmerged index entry: {name}"
                indexed[name] = oid
        object_format = subprocess.check_output(
            ["git", "rev-parse", "--show-object-format"], cwd=ROOT, text=True).strip()
    paths = []
    for line in MANIFEST.read_text().splitlines():
        record = json.loads(line)
        if not record["published"]:
            continue
        relative = Path(record["path"])
        assert not relative.is_absolute() and ".." not in relative.parts
        path = ROOT / relative
        assert path.stat().st_size == record["bytes"], path
        digest = hashlib.sha256()
        blob = hashlib.new(object_format) if tracked else None
        if blob is not None:
            blob.update(f"blob {record['bytes']}\0".encode())
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
                if blob is not None:
                    blob.update(block)
        assert digest.hexdigest() == record["sha256"], path
        if blob is not None:
            assert indexed.get(record["path"]) == blob.hexdigest(), f"Git index byte mismatch: {path}"
        paths.append(record["path"])
    assert len(paths) == summary["totals"]["published_files"]
    if stage_list:
        stage_list.write_bytes(b"\0".join(p.encode() for p in paths) + b"\0")
    derive_results()
    print(f"Verified {len(paths)} published files against SHA256; assessment means and coverage match.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "verify"))
    parser.add_argument("--stage-list", type=Path, help="Write NUL-separated evidence paths for explicit git add -f")
    parser.add_argument("--tracked", action="store_true", help="Also require every published artifact in the Git index")
    args = parser.parse_args()
    if args.action == "build":
        build()
    else:
        verify(args.stage_list, args.tracked)


if __name__ == "__main__":
    main()
