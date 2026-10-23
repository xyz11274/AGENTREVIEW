"""Freeze and replay a complete F/E comparison before final generation.

Only host-prepared invocation values enter this module. It performs no query,
embedding, completion, or scoring call and never changes the evaluation cohort.
"""
from __future__ import annotations

import copy
from collections import Counter
from pathlib import Path

from .constants import ROLES
from .human_token_matching import match_human_memory_tokens, _fragments, _prefix
from .io import atomic_write_json, read_json, value_sha256

PROTOCOL = "human-matched-review-pair-v1"
TABLE_PROTOCOL = "human-matched-review-cohort-v1"


def _prepared(value):
    if isinstance(value, dict):
        messages = value["messages"]
        provenance = value["retrieval_provenance"]
    else:
        messages = value.messages
        provenance = value.retrieval_provenance
    return copy.deepcopy(messages), copy.deepcopy(provenance)


def _human_read(memory):
    value = memory.get("human_read", memory)
    if "text" not in value and "context" in value:
        value = {**value, "text": value["context"]}
    if not isinstance(value.get("text"), str) or not isinstance(value.get("fragments"), list):
        raise ValueError("Comparison needs the host human_read with exact original fragments")
    return copy.deepcopy(value)


def human_read_identity(read):
    """Content/retrieval identity excludes session handles and timing counters.

    Reissuing a read must reproduce its body and selected spans, while current
    cache hits or a fresh session do not pretend to be a changed experiment.
    Full original receipts are retained separately in the frozen pair.
    """
    read = _human_read(read)
    p = read.get("provenance", {})
    binding = {k: v for k, v in p.get("binding", {}).items() if k != "session_id"}
    hits = [{k: v for k, v in hit.items() if k != "handle"} for hit in p.get("hits", [])]
    return value_sha256({"text": read["text"], "fragments": read["fragments"],
                         "query": read.get("query", p.get("query")),
                         "binding": binding, "hits": hits, "reader_protocol": p.get("protocol"),
                         "summary_enabled": p.get("summary_enabled", False)})


def _renderer(prepared):
    messages, provenance = _prepared(prepared)
    assembly = provenance.get("assembly", {})
    descriptor = assembly.get("render_parts")
    if not isinstance(descriptor, dict):
        raise ValueError("Prepared human review needs explicit host render_parts")
    index, parts, order = descriptor.get("message_index"), descriptor.get("parts"), descriptor.get("order")
    separator = descriptor.get("separator", "\n\n")
    if (type(index) is not int or not 0 <= index < len(messages)
            or messages[index].get("role") != "user" or separator != "\n\n"
            or not isinstance(parts, dict) or not isinstance(order, list)
            or len(order) != len(set(order)) or set(order) != set(parts) or order.count("memory") != 1
            or any(not isinstance(v, str) for v in parts.values())):
        raise ValueError("Prepared host render_parts are invalid")
    read = _human_read(provenance.get("memory", {}))
    if parts["memory"] != read["text"]:
        raise ValueError("Human memory render part differs from the exact raw read")

    def render(text):
        if not isinstance(text, str):
            raise TypeError("Matched human context must be text")
        current = {**parts, "memory": text}
        result = copy.deepcopy(messages)
        result[index]["content"] = separator.join(current[key] for key in order if current[key])
        return result

    if render(read["text"]) != messages:
        raise ValueError("Host render_parts cannot reproduce the original complete messages")
    if assembly.get("prompt_sha256") not in (None, value_sha256(messages)):
        raise ValueError("Prepared prompt identity differs from its assembly receipt")
    return render, read, messages, provenance


def match_prepared_human_reviews(left_prepared, right_prepared, *, paper_id, role,
                                 count_chat_tokens, count_text_tokens, model_context,
                                 output_tokens, memory_cap=2048, max_options=4096,
                                 output_path=None):
    if role not in ROLES or not isinstance(paper_id, str) or not paper_id:
        raise ValueError("Matching requires a frozen paper and host role")
    lrender, lread, lmessages, lprovenance = _renderer(left_prepared)
    rrender, rread, rmessages, rprovenance = _renderer(right_prepared)
    if lrender("") != rrender(""):
        raise ValueError("F/E non-memory prompts differ; they do not share the same P0")
    for read in (lread, rread):
        binding = read.get("provenance", {}).get("binding", {})
        if binding.get("role") != role or binding.get("current_paper_id") != paper_id:
            raise ValueError("Prepared human read belongs to another paper or role")
        if read.get("provenance", {}).get("summary_enabled", False):
            raise ValueError("Primary comparison uses the frozen deterministic reader without summary")
    lbinding, rbinding = (read["provenance"]["binding"] for read in (lread, rread))
    shared = {"corpus_id", "reader", "reader_config", "tokenizer_identity", "embedding_identity", "compute_identity"}
    if (not lbinding.get("corpus_id") or any(lbinding.get(k) != rbinding.get(k) for k in shared)
            or lread.get("query") != rread.get("query")):
        raise ValueError("F/E must use the same corpus, query, reader, tokenizer and compute configuration")
    match = match_human_memory_tokens(lread, rread, render_messages=lrender,
        count_chat_tokens=count_chat_tokens, count_text_tokens=count_text_tokens,
        model_context=model_context, output_tokens=output_tokens, memory_cap=memory_cap,
        max_options=max_options)
    arms = {}
    for name, read, messages, provenance, key in (
            ("F", lread, lmessages, lprovenance, "left"),
            ("E", rread, rmessages, rprovenance, "right")):
        matched_read = match[key]
        matched_messages = lrender(matched_read["text"])
        arms[name] = {"before_read": read, "before_read_sha256": human_read_identity(read),
                      "before_messages": messages,
                      "before_messages_sha256": value_sha256(messages),
                      "before_provenance_sha256": value_sha256(provenance),
                      "render_parts": copy.deepcopy(provenance["assembly"]["render_parts"]),
                      "snapshot_binding": copy.deepcopy(read["provenance"]["binding"]),
                      "matched_read": matched_read, "matched_messages": matched_messages,
                      "matched_messages_sha256": value_sha256(matched_messages)}
    record = {"protocol": PROTOCOL, "paper_id": paper_id, "role": role,
              "status": "frozen_before_generation", "baseline_messages_sha256": value_sha256(lrender("")),
              "identical_input": arms["F"]["matched_messages"] == arms["E"]["matched_messages"],
              "arms": arms, "match": {k: v for k, v in match.items()
                  if k not in {"left", "right", "messages_left", "messages_right"}}}
    record["record_id"] = value_sha256(record)
    if output_path is not None:
        atomic_write_json(output_path, record, reject_symlink=True)
    return record


def validate_human_comparison_record(record, *, paper_id=None, role=None, expected_record_id=None):
    record = read_json(record) if isinstance(record, (str, Path)) else copy.deepcopy(record)
    if (record.get("protocol") != PROTOCOL or record.get("status") != "frozen_before_generation"
            or record.get("record_id") != value_sha256({k: v for k, v in record.items() if k != "record_id"})
            or set(record.get("arms", {})) != {"F", "E"}):
        raise ValueError("Frozen human comparison record identity differs")
    if expected_record_id is not None and record["record_id"] != expected_record_id:
        raise ValueError("Human comparison differs from externally frozen record identity")
    if paper_id is not None and record["paper_id"] != paper_id:
        raise ValueError("Human comparison paper identity differs")
    if role is not None and record["role"] != role:
        raise ValueError("Human comparison role identity differs")
    match = record.get("match", {})
    if (match.get("receipt_id") != value_sha256({k:v for k,v in match.items() if k != "receipt_id"})
            or type(match.get("t")) is not int or not 0 <= match["t"] <= match.get("memory_cap", -1)
            or match.get("memory_cap", 2049) > 2048 or match.get("matched") is not True
            or match.get("effective_nonzero_pair") != (match["t"] > 0)):
        raise ValueError("Frozen matching receipt or quota differs")
    baseline_hashes = set()
    for i, name in enumerate(("F", "E")):
        value = record["arms"][name]
        before, after = _fragments(value["before_read"]), _fragments(value["matched_read"])
        if (human_read_identity(value["before_read"]) != value["before_read_sha256"]
                or value_sha256(value["before_messages"]) != value["before_messages_sha256"]
                or value_sha256(value["matched_messages"]) != value["matched_messages_sha256"]):
            raise ValueError("Human comparison content differs from its frozen identity")
        length = sum(len(f["text"]) for f in after)
        if _prefix(before, length) != after:
            raise ValueError("Matched content is not a legal frozen source prefix")
        if (value["matched_read"].get("query") != value["before_read"].get("query")
                or value["matched_read"].get("provenance", {}).get("binding") != value["snapshot_binding"]
                or value["before_read"].get("provenance", {}).get("binding") != value["snapshot_binding"]):
            raise ValueError("Matched content changed its retrieval binding")
        prepared = {"messages": value["before_messages"], "retrieval_provenance": {
            "memory": {"human_read": value["before_read"]},
            "assembly": {"render_parts": value["render_parts"]}}}
        renderer, _, _, _ = _renderer(prepared)
        baseline_hashes.add(value_sha256(renderer("")))
        if renderer(value["matched_read"]["text"]) != value["matched_messages"]:
            raise ValueError("Matched messages change non-memory prompt content")
        measurement = match["after"][i]
        if (measurement["delta_tokens"] != match["t"]
                or measurement["input_tokens"] - match["baseline_tokens"] != match["t"]
                or not 0 <= measurement["block_tokens"] <= match["memory_cap"]
                or measurement["output_tokens"] != match["output_tokens"]
                or measurement["input_tokens"] + match["output_tokens"] > match["model_context"]
                or measurement["messages_sha256"] != value["matched_messages_sha256"]):
            raise ValueError("Matched quota or complete-request receipt is inconsistent")
        if (match["before_fragments"][i] != before or match["after_fragments"][i] != after
                or match["before_text"][i] != value["before_read"]["text"]
                or match["after_text"][i] != value["matched_read"]["text"]):
            raise ValueError("Matched before/after content receipt differs")
    if (baseline_hashes != {record["baseline_messages_sha256"]}
            or match["baseline_messages_sha256"] != record["baseline_messages_sha256"]
            or match["identical_input"] != (record["arms"]["F"]["matched_messages"] == record["arms"]["E"]["matched_messages"])):
        raise ValueError("Matched baseline or identical-input classification differs")

    return record


def replay_human_comparison(record, prepared, *, arm, paper_id=None, role=None,
                            expected_record_id=None, count_chat_tokens=None,
                            count_text_tokens=None):
    record = validate_human_comparison_record(record, paper_id=paper_id, role=role,
                                               expected_record_id=expected_record_id)
    if arm not in {"F", "E"}:
        raise ValueError("Matched replay arm must be F or E")
    renderer, read, messages, _ = _renderer(prepared)
    expected = record["arms"][arm]
    if (human_read_identity(read) != expected["before_read_sha256"]
            or value_sha256(messages) != expected["before_messages_sha256"]
            or value_sha256(renderer("")) != record["baseline_messages_sha256"]):
        raise ValueError("Current raw read or messages differ from the frozen comparison")
    matched_read = copy.deepcopy(expected["matched_read"])
    replayed = renderer(matched_read["text"])
    if value_sha256(replayed) != expected["matched_messages_sha256"]:
        raise ValueError("Matched complete messages differ during replay")
    if (count_chat_tokens is None) != (count_text_tokens is None):
        raise ValueError("Matched replay requires both verified token counters")
    if count_chat_tokens is not None:
        baseline_count, final_count = count_chat_tokens(renderer("")), count_chat_tokens(replayed)
        block_count = count_text_tokens(matched_read["text"])
        m = record["match"]
        arm_index = 0 if arm == "F" else 1
        if (any(type(n) is not int or n < 0 for n in (baseline_count, final_count, block_count))
                or baseline_count != m["baseline_tokens"]
                or final_count - baseline_count != m["t"]
                or final_count != m["after"][arm_index]["input_tokens"]
                or block_count != m["after"][arm_index]["block_tokens"]
                or block_count > m["memory_cap"]
                or final_count + m["output_tokens"] > m["model_context"]):
            raise ValueError("Actual matched replay token accounting differs from frozen receipt")
    return {"messages": replayed, "read": matched_read,
            "provenance": {"comparison_id": record["record_id"], "arm": arm,
                           "t": record["match"]["t"], "messages_sha256": expected["matched_messages_sha256"]}}


def prepare_human_comparison(pairs, *, expected_paper_ids, count_chat_tokens,
                             count_text_tokens, model_context, output_tokens,
                             memory_cap=2048, max_options=4096, output_path=None):
    papers = list(expected_paper_ids)
    if not papers or len(set(papers)) != len(papers):
        raise ValueError("Comparison needs the complete unique frozen paper cohort")
    by_key = {}
    for pair in pairs:
        key = (pair["paper_id"], pair["role"])
        if key in by_key:
            raise ValueError("Comparison repeats a paper-role pair")
        by_key[key] = pair
    if set(by_key) != {(p, r) for p in papers for r in ROLES}:
        raise ValueError("Comparison must materialize every frozen paper and all five roles")
    records = [match_prepared_human_reviews(
        by_key[p, r]["left_prepared"], by_key[p, r]["right_prepared"], paper_id=p, role=r,
        count_chat_tokens=count_chat_tokens, count_text_tokens=count_text_tokens,
        model_context=model_context, output_tokens=output_tokens,
        memory_cap=memory_cap, max_options=max_options) for p in papers for r in ROLES]
    table = {"protocol": TABLE_PROTOCOL, "status": "frozen_before_generation",
             "paper_ids": papers, "roles": list(ROLES), "pairs": records,
             "pair_count": len(records),
             "nonzero_pairs": sum(r["match"]["t"] > 0 for r in records),
             "zero_pairs": sum(r["match"]["t"] == 0 for r in records),
             "t_distribution": dict(sorted(Counter(str(r["match"]["t"]) for r in records).items())),
             "zero_ratio": sum(r["match"]["t"] == 0 for r in records)/len(records),
             "at_memory_cap_ratio": sum(r["match"]["t"] == memory_cap for r in records)/len(records),
             "effective_nonzero_pairs": sum(r["match"]["effective_nonzero_pair"] for r in records),
             "identical_input_pairs": sum(r["match"]["identical_input"] for r in records),
             "nonzero_identical_input_pairs": sum(r["match"]["identical_input"] and r["match"]["t"] > 0 for r in records),
             "zero_reasons": dict(Counter(r["match"]["zero_reason"] for r in records if r["match"]["t"] == 0))}
    table["effective_nonzero_nonidentical_pairs"] = sum(
        r["match"]["t"] > 0 and not r["match"]["identical_input"] for r in records)
    table["evidence_state"] = (
        "no_effective_organization_evidence" if not table["effective_nonzero_nonidentical_pairs"] else
        "contains_degenerate_pairs_report_full_cohort" if table["zero_pairs"] or table["identical_input_pairs"] else
        "nonzero_nonidentical_pairs_present_not_real_model_acceptance")
    table["table_id"] = value_sha256(table)
    if output_path is not None:
        atomic_write_json(output_path, table, reject_symlink=True)
    return table
