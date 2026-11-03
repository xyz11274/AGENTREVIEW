#!/usr/bin/env python3
"""Start or reuse exactly configured owned CoCo SSH forwards; never stop a PID."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "AgentReview"))

from agentreview.research_v2.io import atomic_write_json, read_json, value_sha256
from agentreview.research_v2.local_service import listener_process
from agentreview.research_v2.ssh_service import tunnel_command


def start(config, output_root):
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    services = read_json(config)["services"]
    processes = {}
    for role in ("split", "classify"):
        service = services[role]
        argv = tunnel_command(service)
        try:
            observed = listener_process(service["base_url"])
        except ValueError:
            with (root / (role + ".log")).open("ab") as log:
                child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                         start_new_session=True)
            deadline = time.monotonic() + 20
            while True:
                if child.poll() is not None:
                    raise RuntimeError(f"{role} SSH forward exited; inspect {root / (role + '.log')}")
                try:
                    observed = listener_process(service["base_url"])
                    break
                except ValueError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"{role} SSH forward did not bind its configured port")
                    time.sleep(0.1)
        if observed["uid"] != os.getuid() or observed["argv"] != argv:
            raise ValueError(f"{role} listener belongs to a different process configuration; no process stopped")
        processes[role] = {**observed, "argv_sha256": value_sha256(argv),
                           "base_url": service["base_url"], "status": "forwarder_verified_backend_separate"}
    atomic_write_json(root / "processes.json", {"protocol": "1030-owned-coco-tunnels-v1", "services": processes},
                      immutable=False, reject_symlink=True)
    return processes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=REPO / "config/1030-human-smallflow/remote-services.local.json")
    parser.add_argument("--output-root", type=Path, default=REPO / "artifacts/human-smallflow-1030-20261029/coco-tunnels")
    result = start(**vars(parser.parse_args()))
    print(json.dumps({role: {key: value[key] for key in ("pid", "start_identity", "base_url", "status")}
                      for role, value in result.items()}))


if __name__ == "__main__":
    main()
