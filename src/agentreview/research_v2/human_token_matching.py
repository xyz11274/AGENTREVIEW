"""Bounded, deterministic matching of actual final-chat memory exposure.

No model is called. Only prefixes of host-materialized original fragments are
eligible. The finite candidate set is protocol-visible; a zero result preserves
the evaluation paper and never substitutes an approximate token match.
"""
from __future__ import annotations

import copy

from .human_memory_runtime import _count, _sha, render_fragments
from .io import value_sha256

PROTOCOL = "human-memory-token-matching-v1"
# Bound literal-prefix materialization work as well as callback count. This is
# a protocol constant, never selected from an evaluation score.
MAX_PREFIX_SEARCH_CODEPOINTS = 2097152


def _fragments(result):
    fragments = result.get("fragments", [])
    if not isinstance(fragments, list) or len(fragments) > 20:
        raise ValueError("Matching requires host-materialized original fragments")
    for f in fragments:
        if (not isinstance(f, dict) or not isinstance(f.get("text"), str)
                or type(f.get("start")) is not int or type(f.get("end")) is not int
                or f["start"] < 0 or f["end"] <= f["start"]
                or not isinstance(f.get("source_id"), str) or not isinstance(f.get("field"), str)
                or not f["text"].strip()
                or f["end"]-f["start"] != len(f["text"])
                or f.get("text_sha256") != _sha(f["text"])):
            raise ValueError("Matching fragment provenance differs from original span")
    if sum(len(f["text"]) for f in fragments) > 262144:
        raise ValueError("Matching input exceeds the frozen bounded codepoint envelope")
    ranges = {}
    for f in fragments:
        key = (f["source_id"], f["field"])
        for a, b in ranges.get(key, []):
            if f["start"] < b and a < f["end"]:
                raise ValueError("Matching input may not duplicate overlapping original spans")
        ranges.setdefault(key, []).append((f["start"], f["end"]))
    if result.get("text") != render_fragments(fragments):
        raise ValueError("Matching input must use the deterministic host renderer")
    return copy.deepcopy(fragments)


def _prefix(fragments, length):
    selected = []
    for incoming in fragments:
        if length <= 0:
            break
        f = copy.deepcopy(incoming)
        take = min(length, len(f["text"]))
        if take:
            f["text"] = f["text"][:take]
            f["end"] = f["start"] + take
            f["text_sha256"] = _sha(f["text"])
            if f["text"].strip():
                selected.append(f)
        length -= take
    return selected


def match_human_memory_tokens(left, right, *, render_messages, count_chat_tokens,
                              count_text_tokens, model_context, output_tokens,
                              memory_cap=2048, max_options=4096):
    """Match exact chat delta with a separate rendered-block cap.

    ``render_messages`` is one frozen host builder, with all non-memory prompt
    material identical between both arms. ``max_options`` bounds each side's
    deterministic prefix boundary search, not the evaluation population.
    """
    for name, value in (("model_context", model_context), ("output_tokens", output_tokens),
                        ("memory_cap", memory_cap), ("max_options", max_options)):
        if type(value) is not int or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    if memory_cap > 2048 or not 2 <= max_options <= 16384:
        raise ValueError("Matching exceeds its bounded protocol envelope")
    original = [_fragments(left), _fragments(right)]
    baseline = render_messages("")
    baseline_tokens = count_chat_tokens(baseline)
    if type(baseline_tokens) is not int or baseline_tokens < 0:
        raise ValueError("Chat counter must return a nonnegative integer")
    if baseline_tokens + output_tokens > model_context:
        raise ValueError("Complete empty-memory prompt cannot preserve frozen output budget")

    def measurement(fragments):
        text = render_fragments(fragments)
        messages = render_messages(text)
        total = count_chat_tokens(messages)
        if type(total) is not int or total < 0:
            raise ValueError("Chat counter must return a nonnegative integer")
        return {"block_tokens": _count(count_text_tokens, text),
                "body_tokens": _count(count_text_tokens, "\n\n".join(f["text"] for f in fragments)),
                "body_codepoints": sum(len(f["text"]) for f in fragments),
                "input_tokens": total, "delta_tokens": total-baseline_tokens,
                "output_tokens": output_tokens, "messages_sha256": value_sha256(messages)}

    before = [measurement(fs) for fs in original]
    candidates, considered = [], []
    for fragments in original:
        length = sum(len(f["text"]) for f in fragments)
        option_limit = min(max_options, max(2, MAX_PREFIX_SEARCH_CODEPOINTS // max(1, length)))
        if length + 1 <= option_limit:
            boundaries = list(range(length + 1))
        else:
            # The endpoints plus evenly spaced original-codepoint boundaries.
            # This deliberately makes no monotonicity assumption about BPE.
            boundaries = sorted({i*length//(option_limit-1) for i in range(option_limit)})
        options = {}
        for boundary in boundaries:
            selected = _prefix(fragments, boundary)
            m = measurement(selected)
            t = m["delta_tokens"]
            legal = (0 <= t <= memory_cap and m["block_tokens"] <= memory_cap
                     and m["input_tokens"] + output_tokens <= model_context)
            if selected and (t <= 0 or m["body_tokens"] == 0):
                legal = False
            if legal:
                # Same t: prefer more literal source body, then stable source
                # traversal order. Never pad or duplicate to reach a target.
                previous = options.get(t)
                if previous is None or m["body_codepoints"] > previous[1]["body_codepoints"]:
                    options[t] = (selected, m)
        candidates.append(options)
        considered.append(len(boundaries))
    common = set(candidates[0]) & set(candidates[1])
    if not common or 0 not in common:
        raise ValueError("Frozen renderer has an invalid empty-memory baseline")
    t = max(common)
    zero_reason = None
    if t == 0:
        if not original[0] or not original[1]:
            zero_reason = "one_or_both_roles_have_no_usable_memory"
        else:
            zero_reason = "no_common_nonzero_realized_quota_in_frozen_boundary_set"
    outputs = []
    after = []
    for result, options in zip((left, right), candidates):
        selected, m = options[t]
        text = render_fragments(selected)
        value = copy.deepcopy(result)
        value.update(text=text, fragments=selected, empty=not bool(text))
        value["provenance"] = {**value.get("provenance", {}), "fragments": selected,
                               "block_tokens": m["block_tokens"], "empty": not bool(text),
                               "empty_reason": zero_reason if not text else None,
                               "matching_protocol": PROTOCOL, "realized_delta_tokens": t}
        outputs.append(value); after.append(m)
    receipt = {"protocol": PROTOCOL, "t": t, "matched": True,
               "effective_nonzero_pair": t > 0, "zero_reason": zero_reason,
               "identical_input": render_messages(outputs[0]["text"]) == render_messages(outputs[1]["text"]),
               "memory_cap": memory_cap, "max_options": max_options,
               "boundary_policy": "ordered-original-codepoint-prefix-uniform-work-bounded-v2",
               "max_prefix_search_codepoints": MAX_PREFIX_SEARCH_CODEPOINTS,
               "options_considered": considered, "before": before, "after": after,
               "before_fragments": copy.deepcopy(original), "after_fragments": copy.deepcopy([v["fragments"] for v in outputs]),
               "before_text": [left["text"], right["text"]], "after_text": [v["text"] for v in outputs],
               "baseline_tokens": baseline_tokens, "baseline_messages_sha256": value_sha256(baseline),
               "model_context": model_context, "output_tokens": output_tokens}
    receipt["receipt_id"] = value_sha256(receipt)
    return {**receipt, "left": outputs[0], "right": outputs[1],
            "messages_left": render_messages(outputs[0]["text"]),
            "messages_right": render_messages(outputs[1]["text"])}
