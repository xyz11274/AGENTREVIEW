"""Pinned DeepSeek text tokenizer; API usage remains the billing authority."""

from pathlib import Path
from functools import lru_cache
from collections import OrderedDict
import copy
import hashlib
import json
import re
import threading

from .io import file_sha256
from .vendor.deepseek_v41.encoding import encode_messages
from agentreview.reviewer_runtime.memory_budget import _tokenizer

ROOT = Path(__file__).parent / "vendor/deepseek_v41"
REVISION = "dba1be0a40aa45a94ad051997016db3960a90277"
TOKENIZER_SHA256 = "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b"
ENCODER_SHA256 = "502bdaec8a3fd88ebc24c4721a7038fbe42f2063c664638127056107920035c1"


def tokenizer_identity():
    return {"method": "deepseek-v4.1-local-estimate", "source_revision": REVISION,
            "encoder_sha256": ENCODER_SHA256,
            "literal_body_protocol": "typed-template-controls-raw-bpe-v1",
            "tokenizer": {"path": str(ROOT / "tokenizer.json"), "sha256": TOKENIZER_SHA256}}


def _structure_tokenizer():
    path = ROOT / "tokenizer.json"
    stat = path.stat()
    return _tokenizer(str(path), TOKENIZER_SHA256, stat.st_size, stat.st_mtime_ns)


@lru_cache(maxsize=1)
def _literal_resources(size, mtime_ns):
    """Keep the pinned vocabulary/merges while disabling added-token matching."""
    from tokenizers import Tokenizer
    raw = (ROOT / "tokenizer.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != TOKENIZER_SHA256:
        raise ValueError("DeepSeek text tokenizer differs from its pinned source")
    definition = json.loads(raw)
    controls = {item["content"]: item["id"] for item in definition["added_tokens"]}
    if any(item.get(key) for item in definition["added_tokens"]
           for key in ("single_word", "lstrip", "rstrip")):
        raise ValueError("Typed template control matching requires the pinned literal token boundaries")
    structural = _structure_tokenizer()
    if any(structural.token_to_id(text) != token_id for text, token_id in controls.items()):
        raise ValueError("DeepSeek template control IDs differ from the pinned tokenizer")
    definition["added_tokens"] = []
    literal = Tokenizer.from_str(json.dumps(definition))
    pattern = re.compile("|".join(re.escape(text) for text in sorted(controls, key=len, reverse=True)))
    return literal, pattern, controls


def text_tokenizer():
    """Encode ordinary text literally, including spellings such as <think>."""
    stat = (ROOT / "tokenizer.json").stat()
    return _literal_resources(stat.st_size, stat.st_mtime_ns)[0]


def _typed_chat_token_ids(messages, config):
    """Only controls emitted by the upstream template receive reserved IDs.

    Protect body marker spellings with reversible sentinels before rendering.
    Restore them into ordinary text, merging all adjacent literal fragments
    before BPE so neither markers nor the thinking prefix create fake boundaries.
    Flat text is this runtime's supported API contract; richer forms fail closed.
    """
    allowed = {"role", "content", "reasoning_content", "wo_eos", "task"}
    if (not isinstance(messages, list)
            or any(not isinstance(message, dict) or set(message) - allowed
                   or message.get("role") not in {"system", "user", "assistant", "latest_reminder"}
                   or any(message.get(key) is not None and not isinstance(message[key], str)
                          for key in ("content", "reasoning_content"))
                   for message in messages)):
        raise ValueError("Typed token accounting requires supported flat text messages without tools or media")
    stat = (ROOT / "tokenizer.json").stat()
    literal, control_pattern, controls = _literal_resources(stat.st_size, stat.st_mtime_ns)
    options = {"thinking_mode": "thinking" if config.enable_thinking else "chat",
               "reasoning_effort": config.reasoning_effort}
    original = encode_messages(copy.deepcopy(messages), **options)
    prefix = "__AR_LITERAL_" + hashlib.sha256(original.encode("utf-8")).hexdigest() + "_"
    while prefix in original:
        prefix += "_"
    protected = {}
    def mask(match):
        sentinel = prefix + str(len(protected)) + "__"
        protected[sentinel] = match.group(0)
        return sentinel
    masked = copy.deepcopy(messages)
    for message in masked:
        for key in ("content", "reasoning_content"):
            if isinstance(message.get(key), str):
                message[key] = control_pattern.sub(mask, message[key])
    scaffold = encode_messages(masked, **options)
    typed = re.compile(re.escape(prefix) + r"\d+__|" + control_pattern.pattern)
    ids, ordinary, restored = [], [], []
    cursor = 0
    def flush():
        if ordinary:
            ids.extend(literal.encode("".join(ordinary), add_special_tokens=False).ids)
            ordinary.clear()
    for match in typed.finditer(scaffold):
        text = scaffold[cursor:match.start()]
        ordinary.append(text)
        restored.append(text)
        marker = match.group(0)
        if marker in protected:
            body = protected[marker]
            ordinary.append(body)
            restored.append(body)
        else:
            flush()
            ids.append(controls[marker])
            restored.append(marker)
        cursor = match.end()
    ordinary.append(scaffold[cursor:])
    restored.append(scaffold[cursor:])
    flush()
    if "".join(restored) != original:
        raise ValueError("Typed token framing changed the original upstream-rendered messages")
    return ids


class DeepSeekTextTokenCounter:
    """One pinned in-memory tokenizer; exact scalar and bounded batch counting."""
    def __init__(self):
        self._tokenizer = text_tokenizer()
        self._counts = OrderedDict()
        self._count_lock = threading.RLock()
        self.cache_limit = 131072

    def _key(self, text):
        data = text.encode("utf-8")
        return hashlib.sha256(data).digest(), len(data)

    def _remember(self, key, value):
        self._counts[key] = value
        self._counts.move_to_end(key)
        while len(self._counts) > self.cache_limit:
            self._counts.popitem(last=False)

    def __call__(self, text):
        key = self._key(text)
        with self._count_lock:
            if key in self._counts:
                self._counts.move_to_end(key)
                return self._counts[key]
        value = len(self._tokenizer.encode(text, add_special_tokens=False).ids)
        with self._count_lock:
            self._remember(key, value)
        return value

    def count_batch(self, texts):
        keys = [self._key(text) for text in texts]
        missing, found = {}, {}
        with self._count_lock:
            for key, text in zip(keys, texts):
                if key in self._counts:
                    found[key] = self._counts[key]
                    self._counts.move_to_end(key)
                else:
                    missing.setdefault(key, text)
        pending = list(missing.items())
        # At most 128 encodings live at once; no tokenizer truncation is set.
        for offset in range(0, len(pending), 128):
            batch = pending[offset:offset + 128]
            encoded = self._tokenizer.encode_batch([text for _, text in batch], add_special_tokens=False)
            values = [(key, len(value.ids)) for (key, _), value in zip(batch, encoded)]
            with self._count_lock:
                for key, count in values:
                    found[key] = count
                    self._remember(key, count)
        return [found[key] for key in keys]


@lru_cache(maxsize=1)
def _verify_encoder(size, mtime_ns):
    if file_sha256(ROOT / "encoding.py") != ENCODER_SHA256:
        raise ValueError("DeepSeek message encoder differs from its pinned upstream source")


def count_chat_tokens(messages, config):
    stat = (ROOT / "encoding.py").stat()
    _verify_encoder(stat.st_size, stat.st_mtime_ns)
    count = len(_typed_chat_token_ids(messages, config))
    return {"input_tokens": count, "max_model_len": config.max_model_len,
            "method": "deepseek-v4.1-local-estimate"}


def available_output_tokens(tokens, maximum):
    """Use the available model context without trimming any input text."""
    if type(maximum) is not int or maximum <= 0:
        raise ValueError("Output capacity requires a positive integer")
    remaining = tokens["max_model_len"] - tokens["input_tokens"]
    if remaining <= 0:
        raise ValueError("Complete request exhausts model context; input is never truncated")
    return min(maximum, remaining)
