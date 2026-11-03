"""One fixed, observed FP32 GPU lane using the original complete-input encoder.

Run on the allocated remote host. HTTP binds loopback; use an SSH tunnel.
There is no CPU fallback, input truncation or automatic process replacement.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agentreview.research_v2.paths import resolve_path
from agentreview.operations.configuration import load_runtime_config


def validate_config(config):
    if any(marker in json.dumps(config) for marker in ("<FILL", "__FILL")):
        raise ValueError("Complete all deployment placeholders before starting")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", config["deployment_id"]):
        raise ValueError("A unique filesystem-safe deployment_id is required")
    gpus = config["physical_gpus"]
    if (not isinstance(gpus, list) or not gpus or len(gpus) != len(set(gpus))
            or any(type(g) is not int or g < 0 for g in gpus)):
        raise ValueError("Explicitly allocated distinct physical GPU IDs are required")
    for key in ("port", "max_input_tokens"):
        if type(config[key]) is not int or config[key] <= 0:
            raise ValueError(f"{key} requires a positive integer")
    if config["port"] > 65535:
        raise ValueError("Invalid TCP port")
    for key in ("initial_free_mib", "remaining_free_mib"):
        if type(config[key]) not in (int, float) or not math.isfinite(config[key]) or config[key] <= 0:
            raise ValueError(f"{key} requires an explicit finite positive memory guard")
    files = config["model_files_sha256"]
    if (not isinstance(files, dict) or not {"config.json", "tokenizer.json"} <= set(files)
            or not any(name.endswith(".safetensors") for name in files)):
        raise ValueError("Freeze model config, tokenizer and weight-file identities")
    for name, digest in files.items():
        if Path(name).is_absolute() or ".." in Path(name).parts or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Model file references require relative paths and SHA-256 digests")
    config = dict(config)
    config["output_root"] = str(resolve_path(config["output_root"]))
    return config


def gpu_state():
    rows = subprocess.check_output([
        "nvidia-smi", "--query-gpu=index,uuid,memory.free", "--format=csv,noheader,nounits"
    ], text=True, timeout=10).splitlines()
    return {int(parts[0]): {"uuid": parts[1].strip(), "free_mib": float(parts[2])}
            for parts in (row.split(",") for row in rows)}


def effective_audit(adapter, texts, capacity):
    """Declare the enforced deployment envelope without altering any input."""
    lengths = [adapter.audit_token_lengths([text])["max_token_count_before_truncation"]
               for text in texts]
    return {"total_count": len(texts), "truncated_count": sum(n > capacity for n in lengths),
            "max_token_count_before_truncation": max(lengths, default=0), "max_length": capacity}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    config = validate_config(load_runtime_config(args.config))
    if args.validate_only:
        print(json.dumps({"status": "configuration_valid", "deployment_id": config["deployment_id"]}))
        return
    expected_visible = ",".join(map(str, config["physical_gpus"]))
    if os.environ.get("CUDA_VISIBLE_DEVICES") != expected_visible:
        raise ValueError("CUDA_VISIBLE_DEVICES must exactly match physical_gpus order")
    cards = gpu_state()
    if any(cards[g]["free_mib"] < config["initial_free_mib"] for g in config["physical_gpus"]):
        raise RuntimeError("Allocated GPUs lack required initial free memory; no process changed")
    active = subprocess.check_output([
        "nvidia-smi", "--query-compute-apps=gpu_uuid,pid", "--format=csv,noheader,nounits"
    ], text=True, timeout=10).splitlines()
    allocated_uuids = {cards[g]["uuid"] for g in config["physical_gpus"]}
    if any(row.split(",")[0].strip() in allocated_uuids for row in active):
        raise RuntimeError("Allocated GPU has an existing compute process; no process changed")

    from agentreview.research_v2.io import atomic_write_json, file_sha256, value_sha256
    from memory_evolution.embedding_adapter import Qwen3Embedding
    from huggingface_hub import snapshot_download
    import torch
    from sentence_transformers import SentenceTransformer

    model_root = Path(snapshot_download(config["model"], revision=config["revision"], local_files_only=True))
    actual_files = {str(p.relative_to(model_root)) for p in model_root.rglob("*")
                    if p.is_file() and not {".git", ".cache"} & set(p.relative_to(model_root).parts)}
    if actual_files != set(config["model_files_sha256"]):
        raise ValueError("Freeze every snapshot file, including pooling, module and tokenizer configuration")
    for name, digest in config["model_files_sha256"].items():
        if file_sha256(model_root / name) != digest:
            raise ValueError(f"Embedding source file identity changed: {name}")
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.set_float32_matmul_precision("highest")
    if torch.cuda.device_count() != len(config["physical_gpus"]):
        raise ValueError("Visible GPU count differs from allocated lane")
    adapter = Qwen3Embedding(config["model"], config["revision"], device="cpu",
                             cache_enabled=False, batch_size=1)
    if config["max_input_tokens"] > adapter.max_length:
        raise ValueError("Deployment capacity exceeds original complete-input maximum")
    adapter._load()
    if adapter.runtime_dtype != "float32" or adapter.attention_implementation != "sdpa":
        raise ValueError("Original CPU loading did not produce the frozen FP32 SDPA encoder")
    from sentence_transformers.models import Pooling
    poolings = [module for module in adapter._model if isinstance(module, Pooling)]
    if len(poolings) != 1:
        raise ValueError("Expected exactly one observable last-token pooling module")
    pooling_config = poolings[0].get_config_dict()
    modes = {key: value for key, value in pooling_config.items() if key.startswith("pooling_mode_")}
    if (modes.get("pooling_mode_lasttoken") is not True
            or any(value is not False for key, value in modes.items() if key != "pooling_mode_lasttoken")):
        raise ValueError("Actual pooling module differs from original last-token-only semantics")

    class FixedPlacementSentenceTransformer(SentenceTransformer):
        def to(self, *args, **kwargs):
            if getattr(self, "_fixed_dispatch", False):
                if len(args) != 1 or kwargs or str(args[0]) != "cuda:0":
                    raise ValueError("Remote embedding placement is immutable")
                return self
            return super().to(*args, **kwargs)

    model = adapter._model
    model.__class__ = FixedPlacementSentenceTransformer
    count = len(config["physical_gpus"])
    transformer = model[0].auto_model
    if count == 1:
        model.to("cuda:0")
        device_map = {"": 0}
    else:
        from accelerate import dispatch_model
        total_layers = len(transformer.layers)
        if count > total_layers:
            raise ValueError("More GPUs than transformer layers")
        device_map = {"embed_tokens": 0, "rotary_emb": 0, "norm": count - 1,
                      **{f"layers.{i}": min(i * count // total_layers, count - 1)
                         for i in range(total_layers)}}
        model[0].auto_model = dispatch_model(transformer, device_map=device_map, main_device="cuda:0")
    model._fixed_dispatch = True
    adapter._device = "cuda:0"
    if {str(p.dtype) for p in model.parameters()} != {"torch.float32"}:
        raise ValueError("Remote encoder must retain FP32 on every shard")
    versions = {p: importlib.metadata.version(p) for p in
                ("torch", "transformers", "sentence-transformers", "accelerate")}
    human_identity = {
        "model_id": adapter.model_name, "model_revision": adapter.revision,
        "tokenizer_sha256": file_sha256(model_root / "tokenizer.json"),
        "input_format": adapter.embedding_spec["serialization_version"],
        "pooling": adapter.embedding_spec["pooling"], "normalize": True,
        "dtype": "float32", "lane": "remote:" + config["deployment_id"],
        "attention": adapter.attention_implementation, "batch_size": adapter.batch_size,
        "max_length": min(adapter.max_length, config["max_input_tokens"]),
        "input_contract": adapter.embedding_spec["input_contract"],
        "runtime": versions,
    }
    provider_identity = {
        "protocol": "human-remote-single-lane-embedding-v1",
        "model_id": adapter.model_name, "model_revision": adapter.revision,
        "model_files_sha256": config["model_files_sha256"],
        "physical_gpu_uuids": [cards[g]["uuid"] for g in config["physical_gpus"]],
        "device_map": device_map, "tf32": False, "max_input_tokens": config["max_input_tokens"],
        "original_model_max_length": adapter.max_length,
        "observed_pooling_config": pooling_config,
        "adapter_sha256": file_sha256(Path(__import__(Qwen3Embedding.__module__, fromlist=["x"]).__file__)),
        "service_sha256": file_sha256(__file__),
    }
    # The immutable human vector store keys the human identity itself. Bind
    # hardware, complete model bytes and implementation there as well, so an
    # unchanged deployment label cannot reuse vectors from a changed provider.
    human_identity["remote_provider_sha256"] = value_sha256(provider_identity)
    identity = {**provider_identity, "human_compute_identity": human_identity}
    fingerprint = value_sha256(identity)
    root = Path(config["output_root"])
    if root.is_symlink() or root.parent.resolve() != root.parent:
        raise ValueError("Remote output root must not traverse symbolic links")
    root.mkdir(parents=True, exist_ok=True)
    common = {"fingerprint": fingerprint, "human_compute_identity": human_identity}
    atomic_write_json(root / "identity.json", {**common, "identity": identity}, reject_symlink=True)
    lock, pressured = threading.Lock(), threading.Event()
    state = {"status": "ready", "pid": os.getpid(), **common}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, data):
            body = json.dumps(data, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/identity":
                self.reply(200, {**common, "identity": identity})
            elif self.path == "/health":
                self.reply(503 if pressured.is_set() else 200,
                           {**state, "status": "pressured" if pressured.is_set() else "ready"})
            else:
                self.reply(404, {"error": "unknown endpoint"})

        def do_POST(self):
            if self.path not in {"/audit", "/encode"}:
                return self.reply(404, {"error": "unknown endpoint"})
            if pressured.is_set() or not lock.acquire(blocking=False):
                return self.reply(503, {"error": "encoder busy or under resource pressure"})
            try:
                self.connection.settimeout(10)
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4 * 1024 * 1024:
                    return self.reply(413, {"error": "finite request body limit exceeded"})
                data = json.loads(self.rfile.read(length))
                if data.get("fingerprint") != fingerprint:
                    return self.reply(409, {"error": "frozen encoder identity differs"})
                texts = data.get("texts")
                if (not isinstance(texts, list) or not 0 < len(texts) <= 128
                        or any(not isinstance(text, str) for text in texts)):
                    return self.reply(422, {"error": "one to 128 exact string inputs required"})
                audit = effective_audit(adapter, texts, human_identity["max_length"])
                if self.path == "/audit":
                    return self.reply(200, {**common, "audit": audit})
                if len(texts) != 1 or audit["max_token_count_before_truncation"] > config["max_input_tokens"]:
                    return self.reply(422, {"error": "encoding requires batch=1 within explicit capacity", "audit": audit})
                current = gpu_state()
                if any(current[g]["free_mib"] < config["remaining_free_mib"] for g in config["physical_gpus"]):
                    pressured.set()
                    return self.reply(503, {"error": "allocated GPU free-memory guard"})
                start = time.monotonic()
                vectors = adapter._embed_uncached_batch(texts)
                for gpu in range(count):
                    torch.cuda.synchronize(gpu)
                with (root / "requests.jsonl").open("a") as stream:
                    stream.write(json.dumps({"text_sha256": hashlib.sha256(texts[0].encode()).hexdigest(),
                                             "audit": audit, "seconds": time.monotonic() - start,
                                             "fingerprint": fingerprint}) + "\n")
                self.reply(200, {**common, "vectors": vectors, "audit": audit})
            except torch.cuda.OutOfMemoryError:
                pressured.set()
                self.reply(503, {"error": "remote GPU out of memory; encoder disabled without fallback"})
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                self.reply(422, {"error": "invalid encoder request"})
            finally:
                lock.release()

    server = ThreadingHTTPServer(("127.0.0.1", config["port"]), Handler)
    print(json.dumps(state), flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
