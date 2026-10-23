"""Pinned DeepSeek text tokenizer; API usage remains the billing authority."""

from pathlib import Path
from functools import lru_cache
from collections import OrderedDict
import hashlib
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
            "tokenizer": {"path": str(ROOT / "tokenizer.json"), "sha256": TOKENIZER_SHA256}}


def text_tokenizer():
    path = ROOT / "tokenizer.json"
    stat = path.stat()
    return _tokenizer(str(path), TOKENIZER_SHA256, stat.st_size, stat.st_mtime_ns)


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
    prompt = encode_messages(messages, thinking_mode="thinking" if config.enable_thinking else "chat",
                             reasoning_effort=config.reasoning_effort)
    count = len(text_tokenizer().encode(prompt, add_special_tokens=False).ids)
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
