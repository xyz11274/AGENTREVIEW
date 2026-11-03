"""Start or reuse exactly configured owned CoCo SSH forwards; never stop a PID."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import time

from agentreview.research_v2.paths import resolve_path
from .configuration import load_runtime_config

from agentreview.research_v2.io import atomic_write_json, value_sha256
from agentreview.research_v2.local_service import listener_process
from agentreview.research_v2.ssh_service import tunnel_command


def start(config, output_root):
    root = resolve_path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    services = load_runtime_config(config)["services"]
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
    atomic_write_json(root / "processes.json", {"protocol": "owned-coco-tunnels-v1", "services": processes},
                      immutable=False, reject_symlink=True)
    return processes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("configs/remote-services.local.json"))
    parser.add_argument("--output-root", type=Path, default=Path("outputs/coco-tunnels"))
    result = start(**vars(parser.parse_args()))
    print(json.dumps({role: {key: value[key] for key in ("pid", "start_identity", "base_url", "status")}
                      for role, value in result.items()}))


if __name__ == "__main__":
    main()
