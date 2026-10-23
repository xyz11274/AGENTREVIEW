"""Host-owned human memory: exact spans, immutable vectors and scoped reads.

This module never loads a candidate program or restores candidate-owned state.
An embedding adapter must explicitly attest its complete computation identity;
the legacy encoder's model name alone is deliberately insufficient.
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import math
import threading
from pathlib import Path
import secrets
import time
import importlib.metadata
import re

from .constants import ROLES
from .io import atomic_write_json, read_json, value_sha256

PROTOCOL = "human-role-snapshot-v1"
READER_PROTOCOL = "human-role-reader-v1"
DEFAULT_READER_CONFIG = {
    "top_k": 20, "memory_tokens": 2048,
    "before_tokens": 128, "after_tokens": 128, "adjacent_tokens": 512,
}


def _count(counter, text):
    value = counter(text)
    if type(value) is not int or value < 0:
        raise ValueError("Token counter must return a nonnegative integer")
    return value


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _config(value):
    result = {**DEFAULT_READER_CONFIG, **(value or {})}
    if set(result) != set(DEFAULT_READER_CONFIG):
        raise ValueError("Unknown human reader configuration")
    for key, limit in DEFAULT_READER_CONFIG.items():
        if type(result[key]) is not int or not 0 <= result[key] <= limit:
            raise ValueError("Human reader limits exceed the frozen contract")
    if result["top_k"] == 0 or result["memory_tokens"] == 0:
        raise ValueError("Reader top_k and memory_tokens must be positive")
    return result


def _compute_identity(client, identity, *, require_verified=False):
    declared = identity.get("compute_identity")
    observed = getattr(client, "human_compute_identity", None)
    required = {"model_id", "model_revision", "tokenizer_sha256", "input_format",
                "pooling", "normalize", "dtype", "lane", "runtime"}
    if isinstance(declared, dict) and not declared.get("offline_fixture"):
        required |= {"attention", "batch_size", "max_length", "input_contract"}
    if (not isinstance(declared, dict) or not required <= set(declared)
            or declared != observed):
        raise ValueError("Embedding requires an explicitly verified complete compute identity")
    if any(declared[k] in (None, "") for k in required - {"normalize"}):
        raise ValueError("Embedding compute identity is incomplete")
    if not callable(getattr(client, "audit_token_lengths", None)):
        raise ValueError("Embedding requires actual-input token capacity audit")
    if require_verified and getattr(client, "human_runtime_verified", True) is not True:
        raise ValueError("Embedding computation runtime has not yet been verified")
    return copy.deepcopy(declared)


class VerifiedHumanEmbeddingAdapter:
    """Declare a fixed compute lane only after checking the live provider.

    Construction never loads a model. Providers that expose incomplete runtime
    information need a host verification callback returning the complete
    *observed* identity. Passing a configuration dictionary is not verification.
    Multi-lane fallback providers require a provenance-aware adapter instead.
    """
    def __init__(self, base_client, compute_identity, verify_callback=None):
        self.base_client = base_client
        self._expected = copy.deepcopy(compute_identity)
        self._verify_callback = verify_callback
        self.human_compute_identity = copy.deepcopy(self._expected)
        self.human_runtime_verified = False
        required = {"model_id", "model_revision", "tokenizer_sha256", "input_format",
                    "pooling", "normalize", "dtype", "lane", "runtime"}
        if isinstance(compute_identity, dict) and not compute_identity.get("offline_fixture"):
            required |= {"attention", "batch_size", "max_length", "input_contract"}
        if (not isinstance(compute_identity, dict) or not required <= set(compute_identity)
                or any(compute_identity[k] in (None, "") for k in required - {"normalize"})):
            raise ValueError("Actual embedding runtime is not verified: incomplete frozen identity")
        spec = getattr(base_client, "embedding_spec", {})
        if "gpu" in spec or "cpu" in spec:
            raise ValueError("Multi-lane embedding needs actual per-vector provenance")
        model = getattr(base_client, "model_name", spec.get("model_id"))
        revision = getattr(base_client, "revision", spec.get("model_revision"))
        if ((model and model != compute_identity["model_id"])
                or (revision and revision != compute_identity["model_revision"])):
            raise ValueError("Actual embedding runtime is not verified against model identity")
        if getattr(base_client, "human_compute_identity", None) is not None:
            self._verify()
        elif getattr(base_client, "runtime_dtype", None):
            self._verify()
        elif not callable(getattr(base_client, "_load", None)):
            # Only a real lazy provider may defer verification. An object that
            # merely repeats requested config cannot become a verified adapter.
            self._verify()

    def _observed_identity(self):
        base = self.base_client
        spec = getattr(base, "embedding_spec", {})
        if self._verify_callback is not None:
            return self._verify_callback(base)
        if getattr(base, "human_compute_identity", None) is not None:
            return base.human_compute_identity
        tokenizer_hash = spec.get("tokenizer_sha256")
        if tokenizer_hash is None:
            from .io import file_sha256
            local = Path(str(getattr(base, "model_name", ""))) / "tokenizer.json"
            if local.is_file():
                tokenizer_hash = file_sha256(local)
            else:
                from huggingface_hub import try_to_load_from_cache
                cached = try_to_load_from_cache(base.model_name, "tokenizer.json", revision=base.revision)
                if isinstance(cached, str) and Path(cached).is_file():
                    tokenizer_hash = file_sha256(cached)
        runtime = {name: importlib.metadata.version(name) for name in self._expected["runtime"]}
        observed = {
            "model_id": getattr(base, "model_name", None),
            "model_revision": getattr(base, "revision", None),
            "tokenizer_sha256": tokenizer_hash,
            "input_format": spec.get("input_format", spec.get("serialization_version")),
            "pooling": spec.get("pooling"),
            "normalize": spec.get("normalize_embeddings"),
            "dtype": getattr(base, "runtime_dtype", None),
            "lane": getattr(base, "_device", None), "runtime": runtime,
        }
        for key in self._expected.keys() - observed.keys():
            if key == "attention": observed[key] = getattr(base, "attention_implementation", None)
            elif key == "batch_size": observed[key] = getattr(base, "batch_size", None)
            elif key == "max_length": observed[key] = getattr(base, "max_length", spec.get("max_length"))
            elif key in spec: observed[key] = spec[key]
        return observed

    def _verify(self):
        base, expected = self.base_client, self._expected
        try:
            observed = self._observed_identity()
        except (ImportError, OSError, KeyError, AttributeError) as exc:
            raise ValueError("Actual embedding runtime is not verified: provider evidence missing") from exc
        if observed != expected or any(v in (None, "") for k, v in expected.items() if k != "normalize"):
            raise ValueError("Actual embedding runtime is not verified against the complete frozen identity")
        if not callable(getattr(base, "audit_token_lengths", None)):
            raise ValueError("Verified embedding needs actual-input capacity auditing")
        self.human_runtime_verified = True

    def audit_token_lengths(self, texts):
        if not self.human_runtime_verified:
            loader = getattr(self.base_client, "_load", None)
            if callable(loader):
                loader()  # Future authorized build only; constructor is read-only.
        audit = self.base_client.audit_token_lengths(texts)
        self._verify()
        return audit

    def embed(self, texts):
        if not self.human_runtime_verified:
            self.audit_token_lengths(texts)
        self._verify()
        # Legacy Qwen SQLite cache does not bind runtime lane/dtype. Bypass it;
        # the outer immutable human cache binds the complete actual identity.
        encode = getattr(self.base_client, "_embed_uncached_batch", None)
        if encode is None:
            encode = getattr(self.base_client, "embed", self.base_client)
        values = encode(texts)
        self._verify()
        return values

    def __call__(self, texts):
        return self.embed(texts)


def _vector(values):
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError("Embedding vector must be nonempty")
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in values):
        raise ValueError("Embedding vector must contain finite numbers")
    values = [float(x) for x in values]
    if sum(x*x for x in values) <= 0:
        raise ValueError("Embedding vector must have positive norm")
    return values


class ImmutableHumanVectors:
    """Exact actual-input bytes and attested compute identity form the key."""
    def __init__(self, client, identity, root=None):
        self.client, self.identity = client, _compute_identity(client, identity)
        self.root = Path(root).resolve() if root is not None else None
        self.records = {}
        self._lock = threading.RLock()
        self.stats = {"encoded_texts": 0, "cache_hits": 0, "audited_texts": 0,
                      "audited_input_tokens": 0, "encoded_input_tokens": 0,
                      "cache_hit_input_tokens": 0}

    def encode(self, text):
        if not isinstance(text, str):
            raise TypeError("Embedding input must be an exact string")
        if _compute_identity(self.client, {"compute_identity": self.identity}) != self.identity:
            raise ValueError("Embedding compute identity changed")
        audit = self.client.audit_token_lengths([text])
        _compute_identity(self.client, {"compute_identity": self.identity}, require_verified=True)
        count = audit.get("max_token_count_before_truncation")
        capacity = audit.get("max_length")
        if (type(count) is not int or type(capacity) is not int or capacity <= 0
                or count < 0 or count > capacity or audit.get("truncated_count", 0)):
            raise ValueError("Complete actual embedding input exceeds audited token capacity")
        if self.identity.get("max_length", capacity) != capacity:
            raise ValueError("Actual embedding capacity differs from its frozen compute identity")
        self.stats["audited_texts"] += 1
        self.stats["audited_input_tokens"] += count
        key = value_sha256({"input_utf8_sha256": _sha(text), "compute_identity": self.identity})

        def resolve():
            path = self.root / f"{key}.json" if self.root is not None else None
            existing = read_json(path) if path is not None and path.exists() else self.records.get(key)
            if existing is not None:
                vector = _vector(existing["vector"])
                if (existing.get("cache_key") != key or existing.get("input_utf8_sha256") != _sha(text)
                        or existing.get("compute_identity") != self.identity
                        or existing.get("vector_sha256") != value_sha256(vector)):
                    raise ValueError("Immutable human vector cache identity or bytes changed")
                self.stats["cache_hits"] += 1
                self.stats["cache_hit_input_tokens"] += count
                return vector
            encode = getattr(self.client, "embed", self.client)
            vectors = encode([text])
            if len(vectors) != 1:
                raise ValueError("Encoder must return exactly one vector")
            vector = _vector(vectors[0])
            record = {"cache_key": key, "input_utf8_sha256": _sha(text),
                      "input_utf8_bytes": len(text.encode("utf-8")), "input_tokens": count,
                      "compute_identity": self.identity, "vector": vector,
                      "vector_sha256": value_sha256(vector)}
            if path is not None:
                atomic_write_json(path, record, reject_symlink=True)
            self.records[key] = record
            self.stats["encoded_texts"] += 1
            self.stats["encoded_input_tokens"] += count
            return vector

        if self.root is None:
            with self._lock:
                return resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / f"{key}.lock").open("a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            return resolve()


def render_fragments(fragments):
    """Only host-originated fragments are passed here; metadata is budgeted too."""
    body = "\n\n".join(
        f"[HUMAN REVIEW {f['source_id']} {f['field']} {f['start']}:{f['end']}]\n{f['text']}"
        for f in fragments
    )
    if not body:
        return ""
    return ("[HUMAN MEMORY EVIDENCE RULE]\n"
            "Historical reviews only suggest directions to check. Verify each criticism "
            "against identifiable evidence in the current Frozen Paper; never transfer "
            "a historical paper's defect without current-paper evidence.\n\n" + body)


def _validate_item(item, sources):
    allowed = {"source_id", "paper_id", "field", "start", "end", "target_roles", "group", "order",
               "text", "text_sha256", "source_sha256", "field_sha256", "item_id", "vector", "content_tokens",
               "duplicate_routes_removed"}
    if not isinstance(item, dict) or set(item) - allowed:
        raise ValueError("Human snapshot accepts only validated span metadata, never hidden candidate state")
    source = sources.get(item.get("source_id"))
    if source is None or item.get("field") not in source["fields"]:
        raise ValueError("Item source or field is outside the admitted corpus")
    text = source["fields"][item["field"]]
    start, end = item.get("start"), item.get("end")
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
            or text[start:end] != item.get("text") or not text[start:end].strip()
            or _sha(text[start:end]) != item.get("text_sha256")
            or item.get("paper_id") != source["paper_id"]):
        raise ValueError("Item must preserve an exact nonempty admitted source span")
    if (item.get("source_sha256", source["source_sha256"]) != source["source_sha256"]
            or item.get("field_sha256", source["field_sha256"][item["field"]]) != source["field_sha256"][item["field"]]
            or not isinstance(item.get("group"), str)
            or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", item["group"]) is None
            or type(item.get("order")) is not int or item["order"] < 0
            or type(item.get("duplicate_routes_removed", 0)) is not int
            or item.get("duplicate_routes_removed", 0) < 0):
        raise ValueError("Human item source identity or organization metadata differs")
    roles = item.get("target_roles")
    if (not isinstance(roles, list) or not roles or len(set(roles)) != len(roles)
            or any(r not in ROLES for r in roles)):
        raise ValueError("Item requires validated target roles")


def materialize_human_snapshot(*, corpus, items, program_identity, embedding_client,
                               embedding_identity, token_counter, tokenizer_identity,
                               vector_cache_root=None, output_path=None, reader_config=None,
                               allow_offline_fixture=False, accounting_path=None):
    began = time.monotonic()
    from .human_review_source import validate_corpus
    validate_corpus(corpus, allow_offline_fixture=allow_offline_fixture)
    if not isinstance(program_identity, dict) or not program_identity or not tokenizer_identity:
        raise ValueError("Program and tokenizer identities are required")
    config = _config(reader_config)
    sources = {s["source_id"]: s for s in corpus["sources"]}
    vectors = ImmutableHumanVectors(embedding_client, embedding_identity, vector_cache_root)
    if vectors.identity.get("offline_fixture") and not (
            allow_offline_fixture and corpus.get("status") == "offline_fixture"):
        raise ValueError("Offline embedding fixture cannot materialize an admitted corpus")
    rows, seen = [], set()
    for incoming in items:
        item = copy.deepcopy(incoming)
        _validate_item(item, sources)
        item["target_roles"] = [r for r in ROLES if r in item["target_roles"]]
        item_id = value_sha256({k: v for k, v in item.items() if k not in {"item_id", "vector"}})
        if item_id in seen:
            continue
        seen.add(item_id)
        item["item_id"] = item_id
        item["vector"] = vectors.encode(item["text"])
        item["content_tokens"] = _count(token_counter, item["text"])
        rows.append(item)
    if not rows:
        raise ValueError("All five human role stores are empty; candidate admission refused")
    dimensions = {len(row["vector"]) for row in rows}
    if len(dimensions) != 1:
        raise ValueError("Embedding vector dimensions changed during materialization")
    plan = [{k: v for k, v in row.items() if k not in {"vector", "content_tokens"}}
            for row in rows]
    binding = {"corpus_id": corpus["corpus_id"], "program_identity": copy.deepcopy(program_identity),
               "organization_plan_hash": value_sha256(plan), "embedding_identity": copy.deepcopy(embedding_identity),
               "compute_identity": vectors.identity, "reader": READER_PROTOCOL,
               "reader_config": config, "tokenizer_identity": copy.deepcopy(tokenizer_identity)}
    snapshot = {"protocol": PROTOCOL, "binding": binding, "items": rows,
                "roles": {r: [row["item_id"] for row in rows if r in row["target_roles"]] for r in ROLES},
                "source_fields": {sid: {f: _sha(t) for f, t in source["fields"].items()}
                                  for sid, source in sources.items()}}
    snapshot["snapshot_id"] = value_sha256(snapshot)
    if output_path is not None:
        atomic_write_json(output_path, snapshot, reject_symlink=True)
    # Execution accounting is intentionally outside the content identity: a warm
    # replay has identical snapshot bytes and a distinct invocation receipt.
    if accounting_path is not None or output_path is not None:
        receipt = {"protocol": "human-memory-materialization-accounting-v1",
                   "invocation_id": secrets.token_hex(16), "snapshot_id": snapshot["snapshot_id"],
                   "generated_text_requests": 0, "embedding": copy.deepcopy(vectors.stats),
                   "compute_identity": vectors.identity, "seconds": time.monotonic()-began,
                   "unique_input_texts": len({_sha(row["text"]) for row in rows}),
                   "offline_fixture": corpus.get("status") == "offline_fixture",
                   "nonindependent_cache_reuse": bool(vectors.stats["cache_hits"]),
                   "fee": "unknown", "cache_condition": "cold" if not vectors.stats["cache_hits"] else
                   "warm" if not vectors.stats["encoded_texts"] else "mixed"}
        receipt["receipt_id"] = value_sha256(receipt)
        if accounting_path is not None:
            atomic_write_json(accounting_path, receipt, reject_symlink=True)
        if output_path is not None:
            output = Path(output_path)
            history = output.with_name(output.stem + ".encoding-receipts") / (receipt["invocation_id"] + ".json")
            atomic_write_json(history, receipt, reject_symlink=True)
            # Mutable discovery view; audit consumers bind the immutable receipt
            # below, never this latest-invocation alias as a historical authority.
            view = {**receipt, "immutable_receipt": {"path": str(history.resolve()),
                    "sha256": hashlib.sha256(history.read_bytes()).hexdigest()}}
            atomic_write_json(output.with_name(output.stem + ".encoding-receipt.json"),
                              view, immutable=False, reject_symlink=True)
    return snapshot


def restore_human_snapshot(snapshot, *, corpus, expected_identity=None, allow_offline_fixture=False):
    from .human_review_source import validate_corpus
    validate_corpus(corpus, allow_offline_fixture=allow_offline_fixture)
    snapshot = read_json(snapshot) if isinstance(snapshot, (str, Path)) else copy.deepcopy(snapshot)
    if (snapshot.get("protocol") != PROTOCOL or snapshot.get("snapshot_id") !=
            value_sha256({k: v for k, v in snapshot.items() if k != "snapshot_id"})):
        raise ValueError("Human snapshot identity or bytes changed")
    binding = snapshot["binding"]
    if binding["corpus_id"] != corpus["corpus_id"]:
        raise ValueError("Human snapshot belongs to another corpus")
    if expected_identity is not None and any(
            (snapshot.get(k) if k == "snapshot_id" else binding.get(k)) != v
            for k, v in expected_identity.items()):
        raise ValueError("Human snapshot frozen binding differs")
    _config(binding["reader_config"])
    sources = {s["source_id"]: s for s in corpus["sources"]}
    expected_fields = {sid: {f: _sha(t) for f, t in s["fields"].items()} for sid, s in sources.items()}
    if snapshot.get("source_fields") != expected_fields:
        raise ValueError("Human snapshot source field identity differs")
    for item in snapshot["items"]:
        _validate_item(item, sources)
        _vector(item["vector"])
    roles = {r: [row["item_id"] for row in snapshot["items"] if r in row["target_roles"]] for r in ROLES}
    if roles != snapshot["roles"] or not any(roles.values()):
        raise ValueError("Human snapshot role index differs or is globally empty")
    plan = [{k: v for k, v in row.items() if k not in {"vector", "content_tokens"}} for row in snapshot["items"]]
    if value_sha256(plan) != binding["organization_plan_hash"]:
        raise ValueError("Human organization plan identity differs")
    return snapshot


class HumanMemoryReader:
    """One host invocation; query once, scoped opaque handles, no corpus API."""
    def __init__(self, *, snapshot, corpus, role, current_paper_id, embedding_client,
                 embedding_identity, token_counter, session_id=None, allow_offline_fixture=False,
                 vector_cache_root=None):
        self._snapshot = restore_human_snapshot(snapshot, corpus=corpus,
            expected_identity={"embedding_identity": embedding_identity},
            allow_offline_fixture=allow_offline_fixture)
        if role not in ROLES or not isinstance(current_paper_id, str) or not current_paper_id:
            raise ValueError("A host role and current paper identity are required")
        self._sources = {s["source_id"]: copy.deepcopy(s) for s in corpus["sources"]}
        self._rows = [x for x in self._snapshot["items"] if role in x["target_roles"]]
        self._vectors = ImmutableHumanVectors(embedding_client, embedding_identity, vector_cache_root)
        self._count = token_counter
        self.config = copy.deepcopy(self._snapshot["binding"]["reader_config"])
        self.binding = {**self._snapshot["binding"], "snapshot_id": self._snapshot["snapshot_id"],
                        "role": role, "current_paper_id": current_paper_id,
                        "session_id": session_id or secrets.token_hex(16)}
        self._secret = secrets.token_hex(32)
        self._handles, self._expanded = {}, {}
        self._queried = False
        self._adjacent = {}
        self._query_text = None
        self._query_count = 0

    def _merge_fragments(self, fragments):
        result = []
        for fragment in fragments:
            current = copy.deepcopy(fragment)
            overlaps = [i for i, old in enumerate(result)
                        if (old["source_id"], old["field"]) == (current["source_id"], current["field"])
                        and old["start"] <= current["end"] and current["start"] <= old["end"]]
            if overlaps:
                position = min(overlaps)
                current["start"] = min([current["start"], *[result[i]["start"] for i in overlaps]])
                current["end"] = max([current["end"], *[result[i]["end"] for i in overlaps]])
                current["text"] = self._sources[current["source_id"]]["fields"][current["field"]][current["start"]:current["end"]]
                current["text_sha256"] = _sha(current["text"])
                result = [old for i, old in enumerate(result) if i not in overlaps]
                result.insert(position, current)
            else:
                result.append(current)
        return result

    def _issue(self, value, kind):
        token = value_sha256({"binding": self.binding, "secret": self._secret, "kind": kind, "value": value})
        self._handles[token] = (kind, copy.deepcopy(value))
        return token

    def _get(self, handle, kind):
        value = self._handles.get(handle) if isinstance(handle, str) else None
        if value is None or value[0] != kind:
            raise ValueError("Forged, stale or cross-scope human memory handle")
        return copy.deepcopy(value[1])

    def query(self, query_text, top_k=20):
        if self._queried:
            raise ValueError("Human memory permits only one query per invocation")
        if type(top_k) is not int or not 1 <= top_k <= self.config["top_k"]:
            raise ValueError("Human memory top_k exceeds frozen limit")
        if not isinstance(query_text, str):
            raise TypeError("Human query must be a string")
        self._queried, self._query_text = True, query_text
        if not self._rows or not query_text.strip():
            return []
        self._query_count += 1
        query = self._vectors.encode(query_text)
        norm = math.sqrt(sum(x*x for x in query))
        scored = []
        for row in self._rows:
            vector = row["vector"]
            if len(vector) != len(query):
                raise ValueError("Query and stored embedding dimensions differ")
            score = sum(x*y for x, y in zip(query, vector)) / (norm * math.sqrt(sum(x*x for x in vector)))
            scored.append((score, row["item_id"], row))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [{"handle": self._issue(row, "hit"), "score": score,
                 "item_id": item_id, "source_id": row["source_id"],
                 "field": row["field"], "start": row["start"], "end": row["end"]}
                for score, item_id, row in scored[:top_k]]

    def _adjacent_count(self, proposed):
        chunks = []
        for (sid, field), intervals in sorted(proposed.items()):
            merged = []
            for start, end in sorted(intervals):
                if merged and start <= merged[-1][1]:
                    merged[-1][1] = max(end, merged[-1][1])
                else:
                    merged.append([start, end])
            text = self._sources[sid]["fields"][field]
            chunks.extend(text[start:end] for start, end in merged)
        return _count(self._count, "\n\n".join(chunks))

    def expand_hit(self, handle):
        anchor = self._get(handle, "hit")
        if handle in self._expanded:
            return copy.deepcopy(self._expanded[handle])
        sid, field = anchor["source_id"], anchor["field"]
        text = self._sources[sid]["fields"][field]
        start, end = anchor["start"], anchor["end"]
        expanded_start, expanded_end = start, end
        # Bounded local codepoint search, with exact tokenizer verification at
        # every accepted boundary. No assumption that characters are tokens.
        for side, limit in (("before", self.config["before_tokens"]), ("after", self.config["after_tokens"])):
            origin = start if side == "before" else end
            width = min(origin if side == "before" else len(text)-origin, 2048)
            for step in range(1, width + 1):
                a, b = (origin-step, origin) if side == "before" else (origin, origin+step)
                if _count(self._count, text[a:b]) > limit:
                    continue
                proposed = copy.deepcopy(self._adjacent)
                proposed.setdefault((sid, field), []).append((a, b))
                if self._adjacent_count(proposed) <= self.config["adjacent_tokens"]:
                    if side == "before": expanded_start = a
                    else: expanded_end = b
            a, b = ((expanded_start, start) if side == "before" else (end, expanded_end))
            if a < b:
                self._adjacent.setdefault((sid, field), []).append((a, b))
        fragment = {"source_id": sid, "paper_id": anchor["paper_id"], "field": field,
                    "start": expanded_start, "end": expanded_end,
                    "anchor_start": start, "anchor_end": end,
                    "text": text[expanded_start:expanded_end], "text_sha256": _sha(text[expanded_start:expanded_end])}
        result = {"handle": self._issue(fragment, "entry"), **fragment}
        self._expanded[handle] = result
        return copy.deepcopy(result)

    def select_entries(self, handles, purpose="context"):
        if purpose != "context" or not isinstance(handles, list) or len(handles) > self.config["top_k"]:
            raise ValueError("Invalid human memory selection")
        fragments = []
        for handle in handles:
            fragment = self._get(handle, "entry")
            proposed = self._merge_fragments([*fragments, fragment])
            if _count(self._count, render_fragments(proposed)) <= self.config["memory_tokens"]:
                fragments = proposed
        return [self._issue(fragment, "entry") for fragment in fragments]

    def render(self, handles):
        if not isinstance(handles, list) or len(set(handles)) != len(handles):
            raise ValueError("Duplicate or invalid human memory handles")
        fragments = [self._get(handle, "entry") for handle in handles]
        if fragments != self._merge_fragments(fragments):
            raise ValueError("Overlapping human fragments must be merged before rendering")
        text = render_fragments(fragments)
        if _count(self._count, text) > self.config["memory_tokens"]:
            raise ValueError("Rendered human memory exceeds final block budget")
        return text

    def read(self, query_text):
        hits = self.query(query_text, self.config["top_k"])
        entries = [self.expand_hit(hit["handle"]) for hit in hits]
        handles = self.select_entries([entry["handle"] for entry in entries])
        fragments = [self._get(handle, "entry") for handle in handles]
        text = self.render(handles)
        reason = ("index_empty" if not self._rows else "query_empty" if not hits else
                  "budget_zero" if not text else None)
        provenance = {"protocol": READER_PROTOCOL, "binding": copy.deepcopy(self.binding),
                      "query": query_text, "query_count": self._query_count,
                      "hits": hits, "fragments": fragments, "block_tokens": _count(self._count, text),
                      "adjacent_tokens": self._adjacent_count(self._adjacent),
                      "expansions": [{k: v for k, v in entry.items() if k != "handle"} for entry in entries],
                      "adjacent_intervals": [{"source_id": sid, "field": field, "intervals": intervals}
                          for (sid, field), intervals in sorted(self._adjacent.items())],
                      "empty": not bool(text), "empty_reason": reason,
                      "embedding_accounting": copy.deepcopy(self._vectors.stats),
                      "summary_enabled": False}
        return {"text": text, "query": query_text, "empty": not bool(text),
                "fragments": fragments, "provenance": provenance}
