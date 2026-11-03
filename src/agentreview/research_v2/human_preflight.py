"""Bounded, append-only accounting for explicitly authorized real preflight calls.

This is not an experiment runner. A failed/incomplete reservation is spent;
restarting a process never retries an uncertain network request.
"""
from __future__ import annotations

import fcntl
import copy
import os
import stat
from pathlib import Path

from .io import atomic_write_json, read_json, value_sha256
from .config import ModelConfig
from .llm import completion_payload
from .token_accounting import count_chat_tokens, tokenizer_identity

MAX_CALLS = 5
MAX_INPUT_TOKENS = 50_000
MAX_OUTPUT_TOKENS = 512
PURPOSES = ("empty_memory", "max_memory", "long_paper", "reference_normal", "reference_adversarial")
LIMITS = {"generation_attempts": MAX_CALLS, "total_input_tokens": MAX_INPUT_TOKENS,
          "output_per_request": MAX_OUTPUT_TOKENS, "sdk_retries": 0, "application_retries": 0}


class PreflightBudget:
    def __init__(self, root, plan):
        self.root = Path(root).absolute()
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.resolve() != self.root:
            raise ValueError("Preflight root must not contain symlinks")
        self._plan = copy.deepcopy(plan)
        self._validate_plan()
        atomic_write_json(self.root / "plan.json", self._plan, reject_symlink=True)

    @property
    def plan(self):
        return copy.deepcopy(self._plan)

    def _validate_plan(self):
        plan = self._plan
        if (plan.get("protocol") != "human-real-preflight-plan-v1"
                or plan.get("test_only") is not False or plan.get("limits") != LIMITS
                or plan.get("encoder_identity") != tokenizer_identity()):
            raise ValueError("Explicit frozen preflight plan required")
        self.model = ModelConfig(**plan["model_config"])
        requests = plan.get("requests", [])
        if (len(requests) != 5 or tuple(r.get("purpose") for r in requests) != PURPOSES
                or any(type(r.get("local_input_tokens")) is not int or r["local_input_tokens"] <= 0
                       or type(r.get("max_tokens")) is not int or not 0 < r["max_tokens"] <= MAX_OUTPUT_TOKENS
                       for r in requests)
                or sum(r["local_input_tokens"] for r in requests) > MAX_INPUT_TOKENS):
            raise ValueError("Preflight exceeds the authorized call/input/output envelope")
        for request in requests:
            body = request.get("request")
            if (not isinstance(body, dict) or body.get("data_scope") != "synthetic_non_evaluation"
                    or body.get("test_only") is not False or body.get("max_tokens") != request["max_tokens"]
                    or body.get("purpose") != request["purpose"]
                    or body.get("model_identity") != self.model.identity()
                    or request.get("request_sha256") != value_sha256(body)):
                raise ValueError("Preflight request identity or scope differs")
            messages = body.get("messages")
            if (not isinstance(messages, list) or not messages
                    or any(not isinstance(m, dict) or set(m) != {"role", "content"}
                           or m["role"] not in {"system", "user"}
                           or not isinstance(m["content"], str) for m in messages)):
                raise ValueError("Preflight requires complete literal system/user messages")
            # Validate the bytes that will actually be dispatched, not a second
            # unaudited messages/max_tokens envelope or a self-reported count.
            expected = completion_payload(self.model, messages,
                max_tokens=request["max_tokens"], strict_output=True)
            if (body.get("payload") != expected
                    or set(body) != {"data_scope", "test_only", "purpose", "messages",
                                     "max_tokens", "payload", "model_identity"}
                    or count_chat_tokens(messages, self.model)["input_tokens"] != request["local_input_tokens"]):
                raise ValueError("Actual API payload or complete input/output budget differs")

    def _locked(self):
        path = self.root / ".budget.lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        handle = os.fdopen(fd, "a+")
        info = os.fstat(handle.fileno())
        if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
            handle.close()
            raise ValueError("Preflight lock must be a regular single-link file")
        fcntl.flock(handle, fcntl.LOCK_EX)
        return handle

    def _spent(self):
        self._validate_plan()
        if (self.root / "plan.json").is_symlink() or read_json(self.root / "plan.json") != self._plan:
            raise ValueError("Frozen preflight plan changed during execution or recovery")
        spent = []
        for path in self.root.glob("spent-*.json"):
            if path.is_symlink():
                raise ValueError("Spent request cannot be a symlink")
            row = read_json(path)
            purpose = row.get("purpose")
            expected = next((r for r in self._plan["requests"] if r["purpose"] == purpose), None)
            if (expected is None or path.name != f"spent-{purpose}.json"
                    or row.get("plan_sha256") != value_sha256(self._plan)
                    or any(row.get(key) != value for key, value in expected.items())
                    or type(row.get("attempt")) is not int or not 1 <= row["attempt"] <= MAX_CALLS
                    or row.get("status") != "spent_before_dispatch"):
                raise ValueError("Spent request identity differs from the frozen plan")
            spent.append(row)
        if {r["attempt"] for r in spent} != set(range(1, len(spent) + 1)) or len(spent) > MAX_CALLS:
            raise ValueError("Spent request ordering is corrupt")
        return spent

    def spent(self):
        with self._locked():
            return copy.deepcopy(self._spent())

    def reserve(self, purpose):
        """Durably spend one slot before dispatch; there is no refund API."""
        if purpose not in PURPOSES:
            raise ValueError("Unknown preflight purpose")
        with self._locked():
            spent = self._spent()
            if len(spent) >= MAX_CALLS:
                raise ValueError("All five generation attempts have been spent")
            path = self.root / f"spent-{purpose}.json"
            if path.exists():
                raise ValueError("Preflight purpose already spent; retries are forbidden")
            row = next(r for r in self._plan["requests"] if r["purpose"] == purpose)
            actual_known = 0
            unknown_reserved = 0
            for prior in spent:
                result_path = self.root / prior["purpose"] / "outcome.json"
                result = read_json(result_path) if result_path.exists() else {}
                usage = result.get("usage", {})
                tokens = usage.get("prompt_tokens") if isinstance(usage, dict) else None
                if type(tokens) is int and tokens >= 0:
                    actual_known += tokens
                else:
                    unknown_reserved += prior["local_input_tokens"]
            if actual_known + unknown_reserved + row["local_input_tokens"] > MAX_INPUT_TOKENS:
                raise ValueError("Cumulative API/local-reserved input would exceed authorization")
            record = {**row, "plan_sha256": value_sha256(self._plan),
                      "status": "spent_before_dispatch", "attempt": len(spent) + 1,
                      "known_api_input_before": actual_known,
                      "unknown_reserved_input_before": unknown_reserved}
            atomic_write_json(path, record, reject_symlink=True)
            return copy.deepcopy(row["request"])
