"""Validate allocation, then reuse the existing identity-scoped CoCo launcher."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coco_services import manage


def validate(config):
    if "<FILL" in json.dumps(config):
        raise ValueError("Complete all CoCo deployment placeholders before running")
    if not Path(config["serving_python"]).is_file():
        raise ValueError("Explicit remote serving Python does not exist")
    if not Path(config["state_root"]).is_absolute():
        raise ValueError("state_root must be an explicit absolute directory")
    allocations, ports = [], []
    if set(config["services"]) != {"split", "classify"}:
        raise ValueError("Declare exactly Split and Classify; Judge uses a separate API configuration")
    for role, service in config["services"].items():
        gpus = service["gpus"]
        if (not isinstance(gpus, list) or not gpus
                or any(type(gpu) is not int or gpu < 0 for gpu in gpus)):
            raise ValueError("Explicitly allocated GPU IDs are required")
        allocations.extend(gpus)
        port = service["port"]
        if type(port) is not int or not 0 < port <= 65535:
            raise ValueError("Explicit loopback port is required")
        ports.append(port)
        if service["base_url"] != f"http://127.0.0.1:{port}/v1":
            raise ValueError("Service URL must match its remote loopback listener")
        if not Path(service["model_root"]).is_dir():
            raise ValueError(f"Original {role} model directory is missing")
        for name in ("minimum_free_mib", "maximum_used_mib_before_start"):
            if type(service[name]) is not int or service[name] <= 0:
                raise ValueError("Declare finite positive GPU allocation guards")
    if len(allocations) != len(set(allocations)) or len(ports) != len(set(ports)):
        raise ValueError("Split/Classify GPU allocations and ports must be disjoint")
    return config


def guard(config, role):
    service = config["services"][role]
    rows = subprocess.check_output([
        "nvidia-smi", "--query-gpu=index,uuid,memory.free,memory.used", "--format=csv,noheader,nounits"
    ], text=True, timeout=10).splitlines()
    cards = {int(parts[0]): {"uuid": parts[1].strip(), "free": float(parts[2]), "used": float(parts[3])}
             for parts in (row.split(",") for row in rows)}
    for gpu in service["gpus"]:
        if (cards[gpu]["free"] < service["minimum_free_mib"]
                or cards[gpu]["used"] > service["maximum_used_mib_before_start"]):
            raise RuntimeError("Allocated GPU is occupied or lacks required memory; no process changed")
    active = subprocess.check_output([
        "nvidia-smi", "--query-compute-apps=gpu_uuid,pid", "--format=csv,noheader,nounits"
    ], text=True, timeout=10).splitlines()
    allocated = {cards[gpu]["uuid"] for gpu in service["gpus"]}
    if any(row.split(",")[0].strip() in allocated for row in active):
        raise RuntimeError("Allocated GPU has an existing compute process; no process changed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "start", "status", "stop"))
    parser.add_argument("--config", required=True)
    parser.add_argument("--role", required=True, choices=("split", "classify"))
    args = parser.parse_args()
    config = validate(json.loads(Path(args.config).read_text()))
    if args.action == "start":
        guard(config, args.role)
    print(json.dumps(manage(config, args.role, args.action), indent=2))


if __name__ == "__main__":
    main()
