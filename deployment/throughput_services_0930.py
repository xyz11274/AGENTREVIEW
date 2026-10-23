"""Resource-checked isolated CoCo service control; original services unchanged."""
import argparse
import json
from pathlib import Path
import subprocess
from coco_services import manage


def resource_guard(config, role):
    chosen = set(config["services"][role]["gpus"])
    rows = subprocess.check_output(["nvidia-smi", "--query-gpu=index,memory.used,memory.free",
                                   "--format=csv,noheader,nounits"], text=True, timeout=10)
    values = {int(i): (float(used), float(free)) for i,used,free in
              (line.split(",") for line in rows.splitlines())}
    if any(values[g][0] > 500 or values[g][1] < 22000 for g in chosen):
        raise RuntimeError(f"Isolated {role} GPUs are occupied; no process/service changed: "
                           f"{ {g: values[g] for g in chosen} }")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "status", "plan"))
    parser.add_argument("--config", required=True)
    parser.add_argument("--role", choices=("classify", "split"), required=True)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    if args.action == "start":
        resource_guard(config, args.role)
    print(json.dumps(manage(config, args.role, args.action), indent=2))
